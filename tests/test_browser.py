import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import app
from activity import CONTEXT
from reporting import ReportCancelled
from test_app import quota


BROWSERS = [
    Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe",
    Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
]
BROWSER = next((path for path in BROWSERS if path.is_file()), None)
SUBS = ["00000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000002",
        "00000000-0000-0000-0000-000000000003"]


@unittest.skipUnless(BROWSER and shutil.which("node"), "Browser test requires Chrome/Edge and Node.js 22+")
class BrowserTests(unittest.TestCase):
    def test_select_review_submit_and_track_across_subscriptions(self):
        updates = []
        visited = []

        def azure(*args):
            if args[:2] == ("account", "list"):
                return [{"id": sub, "name": f"Sandbox {i} <safe>", "state": "Enabled", "isDefault": i == 0}
                        for i, sub in enumerate(SUBS)]
            if args[:1] == ("rest",):
                if "/usages?" in args[-1]:
                    return {"value": [{"name": "RegionalVCoreQuotaForSQLDBAndDW", "properties": {
                        "displayName": "Regional vCore quota for SQLDB", "currentValue": 20, "limit": 100}},
                        {"name": "SubscriptionFreeDatabaseDaysLeft", "properties": {
                            "displayName": "Free database countdown", "currentValue": 365, "limit": 365}}]}
                return {"value": [{"name": "eastus", "displayName": "East US"},
                                  {"name": "southeastasia", "displayName": "Southeast Asia"}]}
            if args[:2] == ("provider", "list"):
                return [{"namespace": "Microsoft.Compute"}, {"namespace": "Microsoft.Network"}]
            if args[:2] == ("quota", "list"):
                visited.append(args[args.index("--subscription") + 1])
                if "Microsoft.Network" in args[-1]:
                    raise app.AppError("This provider is not supported in this test region.", 502)
                if "Microsoft.Sql" in args[-1]:
                    raise app.AppError("BadRequest: Unsupported by Microsoft.Quota", 502)
                if "Microsoft.MachineLearningServices" in args[-1]:
                    if CONTEXT.cancel.wait(timeout=10):
                        raise ReportCancelled("Read cancelled.")
                if "Microsoft.Storage" in args[-1]:
                    result = quota("StorageAccounts", limit=250)
                    result["properties"]["name"]["localizedValue"] = "Storage Accounts"
                    return [result]
                return [quota(), quota("fixedLimit", isQuotaApplicable=False)]
            if args[:3] == ("quota", "usage", "list"):
                if "Microsoft.Storage" in args[-1]:
                    return [{"name": "StorageAccounts", "usages": {"value": 92 if "southeastasia" in args[-1] else 2}}]
                return [{"name": "standardTestFamily", "usages": {"value": 8}},
                        {"name": "fixedLimit", "usages": {"value": 1}}]
            if args[:2] == ("quota", "show"):
                return quota()
            if args[:2] == ("resource", "list"):
                return []
            if args[:2] == ("quota", "update"):
                updates.append(args)
                return {}
            if args[:4] == ("quota", "request", "status", "list"):
                return [{"name": "mock-approval", "properties": {"provisioningState": "Succeeded"}}]
            raise AssertionError(f"Unexpected mocked Azure command: {args}")

        with tempfile.TemporaryDirectory() as temporary, patch("app.az", side_effect=azure):
            temporary = Path(temporary)
            server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
            server.app = app.QuotaApp(temporary / "history.sqlite3")
            server_thread = threading.Thread(target=server.serve_forever, daemon=True)
            server_thread.start()
            browser = subprocess.Popen([
                str(BROWSER), "--headless=new", "--remote-debugging-port=0",
                f"--user-data-dir={temporary / 'profile'}", "--no-first-run",
                "--no-default-browser-check", "--disable-gpu",
                "--disable-background-networking", "about:blank",
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                active_port = temporary / "profile" / "DevToolsActivePort"
                deadline = time.monotonic() + 20
                while not active_port.exists() and time.monotonic() < deadline and browser.poll() is None:
                    time.sleep(0.1)
                self.assertTrue(active_port.exists(), "Browser did not start its debugging endpoint")
                port = active_port.read_text().splitlines()[0]
                result = subprocess.run([
                    "node", str(Path(__file__).with_name("browser_smoke.mjs")), port,
                    f"http://127.0.0.1:{server.server_port}",
                ], capture_output=True, text=True, encoding="utf-8", timeout=100)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(len(updates), 2)
                scopes = {args[args.index("--scope") + 1] for args in updates}
                self.assertTrue(all(any(sub in scope for scope in scopes) for sub in SUBS[1:]))
                self.assertNotIn(SUBS[0], visited, "Default/unrelated subscription must never be queried")
                for args in updates:
                    subscription = args[args.index("--subscription") + 1]
                    self.assertIn(f"/subscriptions/{subscription}/", args[args.index("--scope") + 1])
                self.assertEqual(
                    [item["status"] for item in server.app.history()[0]["items"]],
                    ["Submitted", "Submitted"],
                )
            finally:
                server.shutdown()
                server.server_close()
                server_thread.join()
                if browser.poll() is None:
                    subprocess.run(
                        ["powershell", "-NoProfile", "-Command", f"Stop-Process -Id {browser.pid} -Force -ErrorAction SilentlyContinue"],
                        capture_output=True, timeout=10,
                    )
                browser.wait(timeout=10)
                # Chrome's child processes can briefly hold profile files on exit.
                for attempt in range(30):
                    try:
                        shutil.rmtree(temporary / "profile")
                        break
                    except FileNotFoundError:
                        break
                    except PermissionError:
                        if attempt == 29:
                            raise
                        time.sleep(0.1)
