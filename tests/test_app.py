import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import app


SUB = "00000000-0000-0000-0000-000000000001"
SCOPE = {"subscription": SUB, "subscriptionName": "Test subscription",
         "provider": "Microsoft.Compute", "region": "eastus"}


def quota(name="standardTestFamily", limit=10, **extra):
    return {"name": name, "properties": {
        "name": {"value": name, "localizedValue": "Test family vCPUs"},
        "limit": {"value": limit}, "unit": "Count", "resourceType": "dedicated", **extra,
    }}


def request(name="standardTestFamily", **extra):
    return {**SCOPE, "name": name, "label": "Test quota", "limit": 10, "newLimit": 20, **extra}


class AppTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = app.QuotaApp(Path(self.temp.name) / "history.sqlite3")

    def run_batch(self, items, handler):
        self.app.batch_lock.acquire()
        with self.app.db() as db:
            db.execute("INSERT INTO batches VALUES (?,?,?)", ("test", "now", json.dumps(items)))
        with patch("app.az", side_effect=handler) as command:
            self.app.run_batch("test", items)
        return command, self.app.history()[0]["items"]

    def test_default_private_data_lives_outside_the_source_tree(self):
        with patch.dict("os.environ", {"LOCALAPPDATA": self.temp.name}):
            private = app.QuotaApp()
        self.assertEqual(private.database, (Path(self.temp.name) / "AzureQuotaDesk" / "requests.sqlite3").resolve())
        self.assertFalse(private.database.is_relative_to(app.ROOT))

    def test_private_database_inside_source_is_rejected_before_creation(self):
        database = app.ROOT / ".data" / "must-not-create.sqlite3"
        with self.assertRaises(app.AppError):
            app.QuotaApp(database)
        self.assertFalse(database.exists())

    def test_selection_sets_persist_replace_only_with_confirmation_and_delete_without_azure(self):
        data = {"name": "  Production <safe>  ", "subscriptions": [SUB, SUB],
                "regions": ["eastus", "eastus"]}
        with patch("app.az") as command:
            saved = self.app.save_selection_set(data)
            self.assertEqual((saved["name"], saved["subscriptions"], saved["regions"]),
                             ("Production <safe>", [SUB], ["eastus"]))
            with self.assertRaises(app.AppError) as error:
                self.app.save_selection_set({**data, "regions": ["southeastasia"]})
            self.assertEqual(error.exception.status, 409)
            replaced = self.app.save_selection_set({**data, "name": "PRODUCTION <safe>",
                                                     "regions": ["southeastasia"], "replace": True})
            self.assertEqual(saved["id"], replaced["id"])
            restarted = app.QuotaApp(self.app.database)
            self.assertEqual(restarted.selection_sets(), [replaced])
            restarted.delete_selection_set(saved["id"])
            self.assertEqual(self.app.selection_sets(), [])
            with self.assertRaises(app.AppError) as error:
                self.app.delete_selection_set(saved["id"])
            self.assertEqual(error.exception.status, 404)
            command.assert_not_called()

    def test_invalid_selection_sets_are_not_saved(self):
        valid = {"name": "Test", "subscriptions": [SUB], "regions": ["eastus"]}
        for invalid in ({"name": ""}, {"name": " "}, {"name": "x" * 81}, {"name": "a\nb"},
                        {"subscriptions": []}, {"subscriptions": ["not-a-uuid"]}, {"subscriptions": [None]},
                        {"regions": []}, {"regions": ["eastus&bad"]}, {"regions": [None]},
                        {"regions": ["eastus"] * 1001}):
            with self.subTest(invalid=invalid), self.assertRaises(app.AppError):
                self.app.save_selection_set({**valid, **invalid})
        self.assertEqual(self.app.selection_sets(), [])

    def test_normalizes_both_api_and_flat_cli_formats(self):
        usage = {"properties": {"usages": {"value": 8}}}
        row = app.quota_row(quota(), usage, SCOPE)
        self.assertEqual((row["limit"], row["usage"], row["available"]), (10, 8, 2))
        flat = {**quota()["properties"]}
        self.assertEqual(app.quota_row(flat, {"usages": {"value": 0}}, SCOPE)["usage"], 0)
        self.assertEqual(app.quota_row(flat, None, SCOPE)["name"], "standardTestFamily")

    def test_unknown_and_negative_limits_are_not_unlimited_or_requestable(self):
        for value in (None, -1, "Unlimited", True, float("inf")):
            row = app.quota_row(quota(limit=value), None, SCOPE)
            self.assertIsNone(row["limit"])
            self.assertIsNone(row["available"])
            self.assertFalse(row["requestable"])
        self.assertFalse(app.quota_row(quota(isQuotaApplicable=False), None, SCOPE)["requestable"])

    def test_usage_failure_preserves_limits_with_explicit_warning(self):
        with patch("app.az", side_effect=[[quota()], app.AppError("Usage forbidden")]):
            result = self.app.quotas(SCOPE)
        self.assertEqual(result["rows"][0]["limit"], 10)
        self.assertIsNone(result["rows"][0]["usage"])
        self.assertEqual(result["warning"], "Usage forbidden")

    def test_discovery_uses_azure_resource_names_not_arm_resource_types(self):
        q = quota(name="ManagedEnvironmentCount")
        with patch("app.az", side_effect=[[q], [{"name": "ManagedEnvironmentCount", "usages": {"value": 2}}]]) as command:
            row = self.app.quotas({**SCOPE, "provider": "Microsoft.App"})["rows"][0]
        self.assertEqual(row["name"], "ManagedEnvironmentCount")
        self.assertEqual(row["usage"], 2)
        self.assertEqual(command.call_args_list[0].args[:2], ("quota", "list"))
        for call in command.call_args_list:
            self.assertEqual(call.args[call.args.index("--subscription") + 1], SUB)

    def test_batch_needs_confirmation_and_validates_every_item_before_writes(self):
        invalid = [
            {"items": [request()]},
            {"confirmed": True, "items": []},
            {"confirmed": True, "items": [request(), request()]},
            {"confirmed": True, "items": [request(newLimit=True)]},
            {"confirmed": True, "items": [request(newLimit=10)]},
            {"confirmed": True, "items": [request(newLimit=1.5)]},
            {"confirmed": True, "items": [request(name="name&whoami")]},
            {"confirmed": True, "items": [request(region="eastus;whoami")]},
            {"confirmed": True, "items": [request(subscription="not-a-uuid")]},
        ]
        with patch("app.az") as command:
            for payload in invalid:
                with self.subTest(payload=payload), self.assertRaises(app.AppError):
                    self.app.start_batch(payload)
        command.assert_not_called()
        self.assertEqual(self.app.history(), [])

    def test_batch_continues_after_failure_and_preserves_resource_type(self):
        items = [request("changed"), request("valid")]

        def azure(*args):
            if args[:2] == ("quota", "show"):
                return quota(name=args[-1], limit=11 if args[-1] == "changed" else 10)
            return {"id": "azure-request"}

        command, results = self.run_batch(items, azure)
        self.assertEqual([r["status"] for r in results], ["Failed", "Submitted"])
        updates = [c.args for c in command.call_args_list if c.args[:2] == ("quota", "update")]
        self.assertEqual(len(updates), 1)
        self.assertIn("--no-wait", updates[0])
        self.assertEqual(updates[0][-2:], ("--resource-type", "dedicated"))
        self.assertIn("value=20", updates[0])
        for call in command.call_args_list:
            self.assertEqual(call.args[call.args.index("--subscription") + 1], SUB)
        self.assertFalse(self.app.batch_lock.locked())

    def test_non_adjustable_and_unknown_limits_never_write(self):
        for latest in [quota(isQuotaApplicable=False), quota(limit=-1)]:
            command, results = self.run_batch([request()], lambda *args: latest)
            self.assertEqual(results[0]["status"], "Failed")
            self.assertTrue(all(c.args[:2] != ("quota", "update") for c in command.call_args_list))
            with self.app.db() as db:
                db.execute("DELETE FROM batches")

    def test_write_timeout_is_uncertain_and_never_automatically_retried(self):
        def azure(*args):
            if args[:2] == ("quota", "show"):
                return quota()
            raise app.AppError("Timed out", 504)

        command, results = self.run_batch([request()], azure)
        self.assertEqual(results[0]["status"], "Uncertain")
        self.assertEqual(command.call_count, 2)
        self.assertIn("before retrying", results[0]["message"])

    def test_restart_marks_interrupted_items_uncertain_without_replay(self):
        items = [request(status="Queued"), request("other", status="Submitting"), request("done", status="Submitted")]
        with self.app.db() as db:
            db.execute("INSERT INTO batches VALUES (?,?,?)", ("stopped", "now", json.dumps(items)))
        with patch("app.az") as command:
            restarted = app.QuotaApp(self.app.database)
        self.assertEqual([i["status"] for i in restarted.history()[0]["items"]], ["Uncertain", "Uncertain", "Submitted"])
        command.assert_not_called()

    def test_parallel_batch_is_rejected(self):
        self.app.batch_lock.acquire()
        self.addCleanup(self.app.batch_lock.release)
        with self.assertRaises(app.AppError) as caught:
            self.app.start_batch({"confirmed": True, "items": [request()]})
        self.assertEqual(caught.exception.status, 409)

    def test_registration_is_explicit_and_subscription_scoped(self):
        with patch("app.az") as command:
            with self.assertRaises(app.AppError):
                self.app.register({"subscription": SUB})
            command.assert_not_called()
            self.app.register({"subscription": SUB, "confirmed": True})
        command.assert_called_once_with("provider", "register", "--namespace", "Microsoft.Quota", "--subscription", SUB)

    def test_cli_shell_metacharacters_rejected_before_process_launch(self):
        with patch("app.shutil.which", return_value="az.cmd"), patch("app.subprocess.run") as run:
            for malicious in ["x&whoami", "x%PATH%", "x!VAR!", "x\nwhoami", "x|whoami", 'x"whoami']:
                with self.subTest(malicious=malicious), self.assertRaises(app.AppError):
                    app.az("quota", "show", "--resource-name", malicious)
            run.assert_not_called()

    def test_catalog_does_not_change_default_subscription(self):
        with patch("app.az") as command:
            def azure(*args):
                if args[:1] == ("rest",):
                    return {"value": [{"name": "eastus", "displayName": "East US"}]}
                return [{"namespace": "Microsoft.Example"}]
            command.side_effect = azure
            result = self.app.catalog(SUB)
        self.assertIn("Microsoft.Example", result["providers"])
        calls = [c.args for c in command.call_args_list]
        region_call = next(c for c in calls if c[0] == "rest")
        self.assertIn(f"https://management.azure.com/subscriptions/{SUB}/locations?api-version=2022-12-01", region_call)
        self.assertEqual(region_call[region_call.index("--subscription") + 1], SUB)
        self.assertFalse(any(c[:2] == ("account", "set") for c in calls))


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = app.QuotaApp(Path(self.temp.name) / "history.sqlite3")
        self.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        self.server.app = self.app
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def fetch(self, path, method="GET", body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        connection.request(method, path, body=body, headers=headers or {})
        result = connection.getresponse()
        data = result.read()
        status, response_headers = result.status, dict(result.getheaders())
        connection.close()
        return status, data, response_headers

    def test_page_and_static_files_load_but_source_and_database_are_not_served(self):
        status, body, headers = self.fetch("/")
        self.assertEqual(status, 200)
        self.assertIn(self.app.token.encode(), body)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        for path in ("/app.js", "/selection.js", "/styles.css"):
            self.assertEqual(self.fetch(path)[0], 200)
        for path in ("/app.py", "/.data/requests.sqlite3", "/../app.py"):
            self.assertEqual(self.fetch(path)[0], 404)

    def test_api_requires_token_and_rejects_rebinding_and_cross_origin(self):
        self.assertEqual(self.fetch("/api/batches")[0], 403)
        auth = {"X-Session-Token": self.app.token}
        self.assertEqual(self.fetch("/api/batches", headers=auth)[0], 200)
        self.assertEqual(self.fetch("/", headers={"Host": "attacker.example"})[0], 403)
        self.assertEqual(self.fetch("/api/batches", headers={**auth, "Origin": "https://attacker.example"})[0], 403)

    def test_malformed_or_unconfirmed_batch_never_reaches_azure(self):
        auth = {"X-Session-Token": self.app.token, "Content-Type": "application/json"}
        with patch("app.az") as command:
            for body in ("[1]", "{", json.dumps({"items": [request()]})):
                self.assertEqual(self.fetch("/api/batches", "POST", body, auth)[0], 400)
        command.assert_not_called()

    def test_confirmed_http_batch_persists_results(self):
        auth = {"X-Session-Token": self.app.token, "Content-Type": "application/json"}
        with patch("app.az", side_effect=lambda *args: quota() if args[:2] == ("quota", "show") else {}):
            status, body, _ = self.fetch("/api/batches", "POST", json.dumps({"confirmed": True, "items": [request()]}), auth)
            self.assertEqual(status, 202)
            self.assertIn("id", json.loads(body))
            self.assertTrue(self.app.batch_lock.acquire(timeout=5))
            self.app.batch_lock.release()
        self.assertEqual(self.app.history()[0]["items"][0]["status"], "Submitted")

    def test_report_download_authentication_and_xlsx_headers(self):
        auth = {"X-Session-Token": self.app.token, "Content-Type": "application/json"}
        with patch.object(self.app, "subscriptions", return_value=[]):
            status, body, _ = self.fetch("/api/reports", "POST", "{}", auth)
            self.assertEqual(status, 202)
            report_id = json.loads(body)["id"]
            self.assertTrue(self.app.reports.run_lock.acquire(timeout=5))
            self.app.reports.run_lock.release()
        path = f"/api/reports/{report_id}/file"
        self.assertEqual(self.fetch(path)[0], 403)
        status, content, headers = self.fetch(path, headers=auth)
        self.assertEqual(status, 200)
        self.assertTrue(content.startswith(b"PK"))
        self.assertIn(".xlsx", headers["Content-Disposition"])
        self.assertEqual(headers["Content-Type"],
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertEqual(self.fetch("/api/reports", headers=auth)[0], 200)
        results = f"/api/reports/{report_id}/results"
        self.assertEqual(self.fetch(results)[0], 403)
        status, content, _ = self.fetch(results, headers=auth)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(content)["rows"], [])
        self.assertEqual(self.fetch(results + "?limit=201", headers=auth)[0], 400)

    def test_activity_and_read_cancellation_require_session_token(self):
        auth = {"X-Session-Token": self.app.token, "Content-Type": "application/json"}
        self.assertEqual(self.fetch("/api/activity")[0], 403)
        self.assertEqual(self.fetch("/api/activity", headers=auth)[0], 200)
        for path in ("/api/stop-reads", "/api/activity/00000000-0000-0000-0000-000000000001/cancel"):
            self.assertEqual(self.fetch(path, "POST", "{}")[0], 403)
            self.assertEqual(self.fetch(path, "POST", "{}", auth)[0], 200)

    def test_saved_selection_routes_are_authenticated_and_local_only(self):
        auth = {"X-Session-Token": self.app.token, "Content-Type": "application/json"}
        path = "/api/selection-sets"
        data = json.dumps({"name": "Test set", "subscriptions": [SUB], "regions": ["eastus"]})
        with patch("app.az") as command:
            self.assertEqual(self.fetch(path)[0], 403)
            self.assertEqual(self.fetch(path, "POST", data)[0], 403)
            status, body, _ = self.fetch(path, "POST", data, auth)
            self.assertEqual(status, 200)
            saved = json.loads(body)
            self.assertEqual(json.loads(self.fetch(path, headers=auth)[1]), [saved])
            delete = f"{path}/{saved['id']}/delete"
            self.assertEqual(self.fetch(delete, "POST", "{}")[0], 403)
            self.assertEqual(self.fetch(delete, "POST", "{}", auth)[0], 200)
            self.assertEqual(json.loads(self.fetch(path, headers=auth)[1]), [])
            command.assert_not_called()


if __name__ == "__main__":
    unittest.main()
