import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import subprocess
import threading
import tempfile
import time
from urllib.parse import parse_qs, urlparse
import uuid
import webbrowser

from activity import Activity, CONTEXT, command_context, current_context
from paas import PaasReaders, SERVICES
from reporting import ReportCancelled, ReportError, Reports


ROOT = Path(__file__).resolve().parent
PROVIDERS = [
    "Microsoft.Compute",
    "Microsoft.Network",
    "Microsoft.App",
    "Microsoft.Storage",
    "Microsoft.MachineLearningServices",
]
PORTAL = "https://portal.azure.com/#view/Microsoft_Azure_Capacity/QuotaMenuBlade/~/myQuotas"


class AppError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def identifier(value, pattern=r"[A-Za-z0-9][A-Za-z0-9._-]{0,255}"):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise AppError("Invalid Azure identifier.")
    return value


def scope_for(data):
    sub = identifier(data.get("subscription"), r"[0-9a-fA-F-]{36}")
    try:
        uuid.UUID(sub)
    except ValueError:
        raise AppError("Invalid subscription ID.") from None
    provider = identifier(data.get("provider"), r"Microsoft\.[A-Za-z0-9.]+")
    region = identifier(data.get("region"), r"[a-z0-9]+")
    return f"/subscriptions/{sub}/providers/{provider}/locations/{region}"


def az(*args, timeout=180):
    executable = shutil.which("az")
    if not executable:
        raise AppError("Azure CLI is missing. Install it, then run az login.", 503)
    # Azure CLI uses a .cmd launcher on Windows. Reject shell metacharacters even
    # though subprocess is invoked without shell=True.
    basic = lambda arg: bool(re.fullmatch(r"[A-Za-z0-9_./?:=,@+-]+", arg))
    def arm_url(arg):
        parsed = urlparse(arg)
        return (parsed.scheme == "https" and parsed.netloc == "management.azure.com" and not parsed.fragment and
                bool(re.fullmatch(r"[A-Za-z0-9_./?:=,@+%&$~-]+", arg)) and
                not re.search(r"%(?![0-9a-fA-F]{2})", arg))
    if any(not basic(arg) and not (i and args[i - 1] == "--url" and arm_url(arg)) for i, arg in enumerate(args)):
        raise AppError("Unsafe Azure CLI argument.")
    bundled_python = Path(executable).parent.parent / "python.exe"
    launcher = [str(bundled_python), "-IBm", "azure.cli"] if (
        executable.lower().endswith(".cmd") and bundled_python.is_file()
    ) else [executable]
    if executable.lower().endswith(".cmd") and not bundled_python.is_file() and any(not basic(arg) for arg in args):
        raise AppError("This service URL needs the native Azure CLI Python launcher. Repair the Azure CLI installation.", 503)
    timeout = min(timeout, getattr(CONTEXT, "timeout", timeout))
    cancel = getattr(CONTEXT, "cancel", None)
    process = None
    try:
        process = subprocess.Popen(
            [*launcher, *args, "--output", "json", "--only-show-errors"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", shell=False,
        )
        deadline = time.monotonic() + timeout
        while True:
            if cancel and cancel.is_set():
                raise ReportCancelled("Read cancelled by the user.")
            if time.monotonic() >= deadline:
                raise AppError(
                    f"Azure CLI exceeded the {timeout}s timeout. For a submitted change, "
                    "check Azure request status before retrying; it may already have reached Azure.", 504,
                )
            try:
                stdout, stderr = process.communicate(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                continue
    except (ReportCancelled, AppError):
        if process and process.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                     f"Stop-Process -Id {process.pid} -Force -ErrorAction SilentlyContinue"],
                    capture_output=True, timeout=15,
                )
            else:
                process.terminate()
            process.communicate(timeout=15)
        raise
    except OSError:
        raise AppError("Unable to start Azure CLI. Check your installation.", 503) from None
    if process.returncode:
        message = stderr.strip()[-5000:] or "Azure CLI command failed."
        if "MissingRegistration" in message:
            message += "\nRegister Microsoft.Quota for this subscription, then retry after registration completes."
        if "az login" in message or "AADSTS" in message:
            message += "\nRun az login in a terminal, then reconnect."
        raise AppError(message, 502)
    try:
        return json.loads(stdout) if stdout.strip() else {}
    except json.JSONDecodeError:
        raise AppError("Azure CLI returned unexpected output.", 502) from None


def collection(value):
    if isinstance(value, list):
        return value
    if isinstance(value, dict) and isinstance(value.get("value"), list):
        return value["value"]
    raise AppError("Unexpected Azure list response; no results were assumed.", 502)


def properties(item):
    return item.get("properties") or item


def resource_name(item):
    name = properties(item).get("name") or item.get("name")
    return name.get("value") if isinstance(name, dict) else name


def numeric(value):
    return value if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None


def quota_row(item, usage, context):
    prop = properties(item)
    name = resource_name(item)
    label = prop.get("name")
    label = label.get("localizedValue") if isinstance(label, dict) else None
    limit = numeric((prop.get("limit") or {}).get("value"))
    used = numeric((properties(usage).get("usages") or {}).get("value")) if usage else None
    return {
        **context, "name": name, "label": label or name,
        "limit": limit, "usage": used,
        "available": max(0, limit - used) if limit is not None and used is not None else None,
        "unit": prop.get("unit") or "", "resourceType": prop.get("resourceType"),
        "requestable": prop.get("isQuotaApplicable") is not False and limit is not None,
        "source": "Microsoft.Quota", "measurementKind": "Quota", "metricScope": "Regional",
    }


class QuotaApp:
    def __init__(self, database=None):
        self.token = secrets.token_urlsafe(32)
        local_data = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        self.database = (Path(database) if database else local_data / "AzureQuotaDesk" / "requests.sqlite3").resolve()
        if self.database.is_relative_to(ROOT):
            raise AppError("Private data must be outside the application source folder. Choose an external --data-dir.")
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self.batch_lock = threading.Lock()
        self.activity = Activity()
        self.paas = PaasReaders(self, AppError, ReportCancelled, numeric, collection)
        self.catalog_cache = {}
        self.catalog_guard = threading.Lock()
        self.catalog_locks = {}
        with self.db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS batches (id TEXT PRIMARY KEY, created TEXT, items TEXT)")
            db.execute("""CREATE TABLE IF NOT EXISTS selection_sets
                          (id TEXT PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE UNIQUE, data TEXT NOT NULL)""")
            # Never replay writes automatically after a process exits.
            for batch_id, raw in db.execute("SELECT id, items FROM batches").fetchall():
                items = json.loads(raw)
                changed = False
                for item in items:
                    if item["status"] in ("Queued", "Submitting"):
                        item["status"] = "Uncertain"
                        item["message"] = "Application stopped. Check Azure request status before retrying."
                        changed = True
                if changed:
                    db.execute("UPDATE batches SET items=? WHERE id=?", (json.dumps(items), batch_id))
        self.reports = Reports(self)

    command_context = staticmethod(command_context)

    def cli(self, *args):
        def cancelled():
            event = getattr(CONTEXT, "cancel", None)
            if event and event.is_set():
                raise ReportCancelled("Read cancelled by the user.")

        context = current_context()
        if args[:2] in (("quota", "update"), ("provider", "register")):
            context["timeout"] = 180
        with command_context(**context):
            return self.activity.call(az, args, cancelled)

    @contextmanager
    def db(self):
        connection = sqlite3.connect(self.database, timeout=15)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def subscriptions(self):
        return [
            {"id": item["id"], "name": item["name"], "state": item.get("state"),
             "tenantId": item.get("tenantId"), "isDefault": item.get("isDefault", False)}
            for item in collection(self.cli("account", "list", "--all"))
        ]

    def selection_sets(self):
        with self.db() as db:
            return [{"id": key, "name": name, **json.loads(data)} for key, name, data in db.execute(
                "SELECT id,name,data FROM selection_sets ORDER BY name COLLATE NOCASE"
            )]

    def save_selection_set(self, data):
        name = data.get("name")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or any(ord(c) < 32 for c in name):
            raise AppError("Enter a selection-set name of 1 to 80 characters without control characters.")
        name = name.strip()
        subscriptions, regions = data.get("subscriptions"), data.get("regions")
        if any(not isinstance(values, list) or not 1 <= len(values) <= 1000 for values in (subscriptions, regions)):
            raise AppError("Select at least one subscription and region (maximum 1,000 each).")
        try:
            subscriptions = list(dict.fromkeys(str(uuid.UUID(value)) for value in subscriptions))
        except (ValueError, TypeError, AttributeError):
            raise AppError("Invalid saved subscription ID.") from None
        regions = list(dict.fromkeys(identifier(value, r"[a-z0-9]+") for value in regions))
        saved = {"subscriptions": subscriptions, "regions": regions,
                 "updated": datetime.now(timezone.utc).isoformat()}
        with self.db() as db:
            changed = db.execute("""INSERT INTO selection_sets(id,name,data) VALUES (?,?,?)
                                    ON CONFLICT(name) DO UPDATE SET name=excluded.name,data=excluded.data
                                    WHERE ?""",
                                 (str(uuid.uuid4()), name, json.dumps(saved), data.get("replace") is True))
            if not changed.rowcount:
                raise AppError("A set with that name already exists. Reload saved sets and confirm replacement.", 409)
            key = db.execute("SELECT id FROM selection_sets WHERE name=?", (name,)).fetchone()[0]
        return {"id": key, "name": name, **saved}

    def delete_selection_set(self, key):
        with self.db() as db:
            if not db.execute("DELETE FROM selection_sets WHERE id=?", (key,)).rowcount:
                raise AppError("Saved selection not found.", 404)
        return {"message": "Saved selection deleted. Current choices and Azure resources are unchanged."}

    def catalog(self, subscription, refresh=False):
        identifier(subscription, r"[0-9a-fA-F-]{36}")
        with self.catalog_guard:
            lock = self.catalog_locks.setdefault(subscription, threading.Lock())
        while not lock.acquire(timeout=0.1):
            event = getattr(CONTEXT, "cancel", None)
            if event and event.is_set():
                raise ReportCancelled("Catalog discovery cancelled.")
        try:
            cached = self.catalog_cache.get(subscription)
            if not refresh and cached and time.monotonic() - cached[0] < 600:
                return cached[1]
            context = current_context()

            def call(*args):
                with command_context(**context):
                    return self.cli(*args)

            with ThreadPoolExecutor(max_workers=2) as pool:
                regions = pool.submit(
                    call, "rest", "--method", "get", "--subscription", subscription, "--url",
                    f"https://management.azure.com/subscriptions/{subscription}/locations?api-version=2022-12-01",
                )
                providers = pool.submit(call, "provider", "list", "--subscription", subscription)
                result = {
                    "regions": [{"name": r["name"], "label": r["displayName"]}
                                for r in collection(regions.result())],
                    "providers": sorted(set(PROVIDERS + [
                        p["namespace"] for p in collection(providers.result())
                        if p["namespace"].startswith("Microsoft.")
                    ])),
                    "capturedAt": datetime.now(timezone.utc).isoformat(),
                }
            self.catalog_cache[subscription] = (time.monotonic(), result)
            return result
        finally:
            lock.release()

    def quotas(self, data):
        scope = scope_for(data)
        try:
            cached_error = self.paas.probe_error(data) if data["provider"] in SERVICES else None
            if cached_error:
                raise cached_error
            limits = collection(self.cli("quota", "list", "--subscription", data["subscription"], "--scope", scope))
        except AppError as error:
            if data["provider"] not in SERVICES or error.status in (503, 504) or any(
                word in str(error).lower() for word in ("aadsts", "az login", "expired", "authentication")
            ):
                raise
            self.paas.probe_error(data, error)
            return self.paas.read(data, error)
        if not limits and data["provider"] in SERVICES:
            return self.paas.read(data)
        warning = None
        try:
            usage = {resource_name(u): u for u in collection(self.cli(
                "quota", "usage", "list", "--subscription", data["subscription"], "--scope", scope,
            ))}
        except AppError as error:
            usage = {}
            warning = str(error)
        rows = [quota_row(item, usage.get(resource_name(item)), data) for item in limits]
        if data["provider"] == "Microsoft.Sql":
            extra = self.paas.read(data)
            rows.extend(extra["rows"])
            warning = "\n".join(filter(None, (warning, extra["warning"])))
        return {"rows": rows, "warning": warning}

    def history(self):
        with self.db() as db:
            return [
                {"id": batch_id, "created": created, "items": json.loads(items)}
                for batch_id, created, items in db.execute(
                    "SELECT id, created, items FROM batches ORDER BY created DESC LIMIT 50"
                )
            ]

    def save_batch(self, batch_id, items):
        with self.db() as db:
            db.execute("UPDATE batches SET items=? WHERE id=?", (json.dumps(items), batch_id))

    def start_batch(self, data):
        if data.get("confirmed") is not True:
            raise AppError("Review and explicitly confirm the batch first.")
        raw_items = data.get("items")
        if not isinstance(raw_items, list) or not 1 <= len(raw_items) <= 100:
            raise AppError("A batch must contain between 1 and 100 requests.")
        items, seen = [], set()
        for raw in raw_items:
            if not isinstance(raw, dict):
                raise AppError("Invalid batch item.")
            if raw.get("source", "Microsoft.Quota") != "Microsoft.Quota" or raw.get("measurementKind", "Quota") != "Quota":
                raise AppError("Service-specific usage, inventory and coverage rows are read-only. Use Azure Portal/support.")
            scope = scope_for(raw)
            name = identifier(raw.get("name"))
            limit = raw.get("newLimit")
            current = raw.get("limit")
            if type(limit) is not int or not 0 < limit <= 9007199254740991:
                raise AppError("Requested limits must be positive safe whole numbers.")
            if numeric(current) is None or limit <= current:
                raise AppError("Each requested limit must exceed its displayed current limit.")
            key = (scope, name)
            if key in seen:
                raise AppError("Duplicate quota in batch.")
            seen.add(key)
            items.append({
                "subscription": raw["subscription"], "subscriptionName": str(raw.get("subscriptionName", raw["subscription"]))[:300],
                "provider": raw["provider"], "region": raw["region"], "name": name,
                "label": str(raw.get("label", name))[:300],
                "limit": current, "newLimit": limit, "status": "Queued", "message": "",
            })
        if not self.batch_lock.acquire(blocking=False):
            raise AppError("A batch is already running. Wait for it to finish.", 409)
        batch_id = str(uuid.uuid4())
        try:
            with self.db() as db:
                db.execute("INSERT INTO batches VALUES (?,?,?)", (
                    batch_id, datetime.now(timezone.utc).isoformat(), json.dumps(items),
                ))
            threading.Thread(target=self.run_batch, args=(batch_id, items), daemon=True).start()
        except Exception:
            self.batch_lock.release()
            raise
        return {"id": batch_id}

    def run_batch(self, batch_id, items):
        try:
            for item in items:
                writing = False
                try:
                    item["status"] = "Submitting"
                    self.save_batch(batch_id, items)
                    scope = scope_for(item)
                    latest = self.cli("quota", "show", "--subscription", item["subscription"],
                                "--scope", scope, "--resource-name", item["name"])
                    prop = properties(latest)
                    current = numeric((prop.get("limit") or {}).get("value"))
                    if prop.get("isQuotaApplicable") is False or current is None:
                        raise AppError("Quota is not adjustable through this API. Use Azure My quotas or support.")
                    if current != item["limit"]:
                        raise AppError("Quota changed since review. Refresh and review a new request.")
                    args = [
                        "quota", "update", "--subscription", item["subscription"],
                        "--scope", scope, "--resource-name", item["name"],
                        "--limit-object", f"value={item['newLimit']}", "--no-wait",
                    ]
                    resource_type = prop.get("resourceType")
                    if resource_type:
                        args += ["--resource-type", identifier(resource_type)]
                    writing = True
                    result = self.cli(*args)
                    item["status"] = "Submitted"
                    item["message"] = "Sent to Azure; not an approval. Refresh Azure status for this scope."
                    item["response"] = result
                except Exception as error:
                    item["status"] = "Uncertain" if writing else "Failed"
                    item["message"] = str(error)
                    if writing:
                        item["message"] += "\nCheck Azure status before retrying; no automatic retry was made."
                self.save_batch(batch_id, items)
        finally:
            self.batch_lock.release()

    def register(self, data):
        if data.get("confirmed") is not True:
            raise AppError("Provider registration needs explicit confirmation.")
        subscription = identifier(data.get("subscription"), r"[0-9a-fA-F-]{36}")
        self.cli("provider", "register", "--namespace", "Microsoft.Quota", "--subscription", subscription)
        return {"message": "Microsoft.Quota registration requested. It may take several minutes; retry the scan afterward."}


class Handler(BaseHTTPRequestHandler):
    server_version = "AzureQuotaDesk"

    def log_message(self, format, *args):
        pass

    def send(self, status, content, mime="application/json", filename=None):
        stream = hasattr(content, "read")
        body = json.dumps(content).encode() if mime == "application/json" else content
        if stream:
            size = content.seek(0, 2)
            content.seek(0)
        else:
            size = len(body)
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; "
                         "form-action 'self'; base-uri 'none'")
        self.end_headers()
        if stream:
            shutil.copyfileobj(content, self.wfile)
        else:
            self.wfile.write(body)

    def handle_request(self):
        try:
            host = self.headers.get("Host", "")
            port = self.server.server_port
            if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                raise AppError("Local access only.", 403)
            origin = self.headers.get("Origin")
            if origin and origin != f"http://{host}":
                raise AppError("Cross-origin requests are not allowed.", 403)
            url = urlparse(self.path)
            app = self.server.app
            if url.path.startswith("/api/"):
                if not secrets.compare_digest(self.headers.get("X-Session-Token", ""), app.token):
                    raise AppError("Invalid session. Reload the page.", 403)
                params = {k: v[0] for k, v in parse_qs(url.query).items()}
                if self.command == "POST":
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 262144:
                        raise AppError("Invalid request size.", 413)
                    data = json.loads(self.rfile.read(size))
                    if not isinstance(data, dict):
                        raise AppError("Expected a JSON object.")
                    if url.path == "/api/batches":
                        return self.send(202, app.start_batch(data))
                    if url.path == "/api/register":
                        return self.send(200, app.register(data))
                    if url.path == "/api/reports":
                        return self.send(202, app.reports.start(data))
                    if url.path == "/api/selection-sets":
                        return self.send(200, app.save_selection_set(data))
                    selection_delete = re.fullmatch(r"/api/selection-sets/([0-9a-f-]{36})/delete", url.path)
                    if selection_delete:
                        return self.send(200, app.delete_selection_set(selection_delete[1]))
                    if url.path == "/api/stop-reads":
                        if app.reports.active_id:
                            try:
                                app.reports.cancel(app.reports.active_id)
                            except ReportError:
                                pass
                        stopped = app.activity.cancel()
                        return self.send(200, {"message": "Read cancellation requested. Quota writes are not cancelled.",
                                               "commands": len(stopped)})
                    cancel_command = re.fullmatch(r"/api/activity/([0-9a-f-]{36})/cancel", url.path)
                    if cancel_command:
                        jobs = app.activity.cancel(cancel_command[1])
                        for job in set(jobs) - {None}:
                            try:
                                app.reports.cancel(job)
                            except ReportError:
                                pass
                        return self.send(200, {"message": "Read cancellation requested."})
                    report_cancel = re.fullmatch(r"/api/reports/([0-9a-f-]{36})/cancel", url.path)
                    if report_cancel:
                        return self.send(200, app.reports.cancel(report_cancel[1]))
                elif self.command == "GET":
                    if url.path == "/api/subscriptions":
                        return self.send(200, app.subscriptions())
                    if url.path == "/api/selection-sets":
                        return self.send(200, app.selection_sets())
                    if url.path == "/api/catalog":
                        return self.send(200, app.catalog(params.get("subscription"), params.get("refresh") == "1"))
                    if url.path == "/api/activity":
                        return self.send(200, app.activity.snapshot())
                    if url.path == "/api/quotas":
                        return self.send(200, app.quotas(params))
                    if url.path == "/api/batches":
                        return self.send(200, app.history())
                    if url.path == "/api/reports":
                        return self.send(200, app.reports.list())
                    report_results = re.fullmatch(r"/api/reports/([0-9a-f-]{36})/results", url.path)
                    if report_results:
                        return self.send(200, app.reports.results(report_results[1], params))
                    report_file = re.fullmatch(r"/api/reports/([0-9a-f-]{36})/file", url.path)
                    if report_file:
                        with tempfile.TemporaryFile() as output:
                            app.reports.workbook(report_file[1], output)
                            return self.send(
                                200, output,
                                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                filename=f"azure-quotas-{report_file[1]}.xlsx",
                            )
                    if url.path == "/api/requests":
                        return self.send(200, collection(app.cli(
                            "quota", "request", "status", "list",
                            "--subscription", params["subscription"], "--scope", scope_for(params),
                        )))
                raise AppError("API route not found.", 404)
            if self.command != "GET":
                raise AppError("Method not allowed.", 405)
            files = {"/": ("index.html", "text/html; charset=utf-8"),
                     "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                     "/selection.js": ("selection.js", "text/javascript; charset=utf-8"),
                     "/styles.css": ("styles.css", "text/css; charset=utf-8")}
            if url.path not in files:
                raise AppError("Not found.", 404)
            filename, mime = files[url.path]
            body = (ROOT / "static" / filename).read_bytes()
            if filename == "index.html":
                body = body.replace(b"__SESSION_TOKEN__", app.token.encode())
            self.send(200, body, mime)
        except (ValueError, KeyError, TypeError):
            self.send(400, {"error": "Invalid request data."})
        except (AppError, ReportError) as error:
            self.send(error.status, {"error": str(error)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            self.send(500, {"error": "Unexpected server error. Check Azure CLI and restart the app."})

    def do_GET(self):
        self.handle_request()

    def do_POST(self):
        self.handle_request()


def main():
    parser = argparse.ArgumentParser(description="Local Azure subscription and quota dashboard")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--data-dir", type=Path, help="Private history directory outside the source tree (default: LocalAppData\\AzureQuotaDesk)")
    options = parser.parse_args()
    app = QuotaApp(options.data_dir / "requests.sqlite3" if options.data_dir else None)
    server = ThreadingHTTPServer(("127.0.0.1", options.port), Handler)
    server.app = app
    url = f"http://127.0.0.1:{server.server_port}"
    print(f"Azure Quota Desk: {url}\nUses your Azure CLI session. Press Ctrl+C to stop.", flush=True)
    if not options.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
