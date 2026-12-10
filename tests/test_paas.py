from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch, Mock

import app
from activity import command_context
from reporting import ReportCancelled
from test_app import SUB, SCOPE, request


class PaasTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = app.QuotaApp(Path(self.temp.name) / "history.sqlite3")

    def test_sql_cli_first_then_paginated_regional_usage_and_honest_mi_gap(self):
        calls = []
        context = {**SCOPE, "provider": "Microsoft.Sql"}
        def azure(*args):
            calls.append(args)
            if args[:2] == ("quota", "list"):
                raise app.AppError("BadRequest: provider not supported", 502)
            if args[0] == "rest":
                url = args[-1]
                metric = {"name": "ServerQuota" if "page=2" in url else "RegionalVCoreQuotaForSQLDBAndDW",
                          "properties": {"currentValue": 10, "limit": 300, "displayName": "SQL Database vCores"}}
                return {"value": [metric], **({} if "page=2" in url else {"nextLink": url + "&page=2"})}
            return []
        with patch("app.az", side_effect=azure):
            result = self.app.quotas(context)
        self.assertEqual(calls[0][:2], ("quota", "list"))
        self.assertEqual(sum(call[0] == "rest" for call in calls), 2)
        self.assertEqual(result["rows"][0]["available"], 290)
        self.assertTrue(any(r["measurementKind"] == "Coverage gap" and "MI" in r["label"] for r in result["rows"]))
        self.assertTrue(all(not r["requestable"] for r in result["rows"]))
        for call in calls:
            self.assertEqual(call[call.index("--subscription") + 1], SUB)
        for call in (c for c in calls if c[0] == "resource"):
            self.assertEqual(call[call.index("--location") + 1], "eastus")
        self.assertIn("hardware generation", result["warning"])

    def test_returned_mi_metric_not_confused_with_sqldb_and_zero_sql_limit_is_real(self):
        context = {**SCOPE, "provider": "Microsoft.Sql"}
        def azure(*args):
            if args[:2] == ("quota", "list"):
                return []
            if args[0] == "rest":
                return {"value": [{"name": "SubscriptionSQLManagedInstanceStandardSeriesVCoreQuota", "properties": {
                    "currentValue": 0, "limit": 0, "displayName": "Managed Instance vCores"}}]}
            return []
        with patch("app.az", side_effect=azure):
            rows = self.app.quotas(context)["rows"]
        self.assertEqual(rows[0]["limit"], 0)
        self.assertFalse(any(r["measurementKind"] == "Coverage gap" for r in rows))

    def test_free_mi_vcore_hours_do_not_prove_quota_coverage_or_become_consumed_capacity(self):
        context = {**SCOPE, "provider": "Microsoft.Sql"}
        metrics = [{"name": name, "properties": {"currentValue": 365, "limit": 365}}
                   for name in ("SubscriptionFreeDatabaseDaysLeft", "SubscriptionSQLManagedInstanceFreeTokensLeft",
                                "SubscriptionSQLManagedInstanceFreeTokenRefreshDaysLeft",
                                "SubscriptionSQLManagedInstanceFreeMonthsLeft")]
        def azure(*args):
            return {"value": metrics} if args[0] == "rest" else []
        with patch("app.az", side_effect=azure):
            rows = self.app.quotas(context)["rows"]
        self.assertTrue(all(r["measurementKind"] == "Informational" and r["available"] is None and
                            not r["utilizationApplicable"] for r in rows[:4]))
        self.assertTrue(any(r["measurementKind"] == "Coverage gap" for r in rows))
        global_row = self.app.paas.usage_rows(
            [{"name": "FreeLimitQuota", "properties": {"currentValue": 1, "limit": 10}}], context, "SQL")[0]
        self.assertEqual(global_row["metricScope"], "Subscription-wide (not regional)")

    def test_redis_counts_are_regional_and_never_reported_as_quota(self):
        def azure(*args):
            if args[0] == "quota":
                raise app.AppError("Unsupported", 502)
            resource_type = args[args.index("--resource-type") + 1]
            return [{"id": f"/subscriptions/{SUB}/resourceGroups/rg/providers/{resource_type}/selected",
                     "name": "selected", "type": resource_type, "location": "East US"},
                    {"id": f"/subscriptions/{SUB}/resourceGroups/rg/providers/{resource_type}/other-region",
                     "name": "other-region", "type": resource_type, "location": "West US"}]
        with patch("app.az", side_effect=azure):
            result = self.app.quotas({**SCOPE, "provider": "Microsoft.Cache"})
        self.assertEqual([r["usage"] for r in result["rows"]], [1, 1])
        self.assertTrue(all(r["limit"] is None and r["available"] is None and not r["requestable"] for r in result["rows"]))
        self.assertTrue(all(r["measurementKind"] == "Inventory" for r in result["rows"]))

    def test_cosmos_replica_selection_keeps_identity_scope_and_bounded_details(self):
        def azure(*args):
            if args[0] == "quota":
                raise app.AppError("BadRequest", 502)
            if args[:2] == ("cosmosdb", "list"):
                return [{"id": f"/subscriptions/{SUB}/resourceGroups/rg space/providers/Microsoft.DocumentDB/databaseAccounts/account-{i}",
                         "name": f"account-{i}", "location": "West US", "readLocations": [{"locationName": "East US"}]}
                        for i in range(26)]
            if args[0] == "resource":
                return []
            self.assertIn("rg%20space", args[-1])
            return {"value": [{"name": {"value": "Storage", "localizedValue": "Storage"},
                               "currentValue": 1, "limit": 0, "unit": "Bytes"}]}
        with patch("app.az", side_effect=azure):
            result = self.app.quotas({**SCOPE, "provider": "Microsoft.DocumentDB"})
        accounts = [r for r in result["rows"] if r["resourceId"]]
        self.assertEqual(len(accounts), 25)
        self.assertNotEqual(accounts[0]["resourceId"], accounts[1]["resourceId"])
        self.assertTrue(all(r["limit"] is None and "Account-wide" in r["metricScope"] for r in accounts))
        self.assertEqual(result["rows"][0]["usage"], 26)
        self.assertIn("coverage is partial", result["warning"])
        self.assertIn("not establish", result["warning"])

    def test_authentication_and_timeout_failures_do_not_launch_fallback_reads(self):
        for error in (app.AppError("Please run az login", 502), app.AppError("Read timed out", 504)):
            with patch("app.az", side_effect=error) as command, self.assertRaises(app.AppError):
                self.app.quotas({**SCOPE, "provider": "Microsoft.Sql"})
            self.assertEqual(command.call_count, 1)

    def test_acr_usage_retains_registry_scope_and_resource_identity(self):
        resource = {"id": f"/subscriptions/{SUB}/resourceGroups/rg/providers/Microsoft.ContainerRegistry/registries/demoacr",
                    "name": "demoacr", "location": "eastus", "type": "Microsoft.ContainerRegistry/registries"}
        def azure(*args):
            if args[0] == "quota":
                return []
            if args[0] == "resource":
                return [resource]
            self.assertEqual(args[:2], ("acr", "show-usage"))
            return {"value": [{"name": "Size", "currentValue": 40, "limit": 100, "unit": "Bytes"}]}
        with patch("app.az", side_effect=azure):
            rows = self.app.quotas({**SCOPE, "provider": "Microsoft.ContainerRegistry"})["rows"]
        usage = next(r for r in rows if r["measurementKind"] == "Service usage/limit")
        self.assertEqual((usage["available"], usage["resourceId"], usage["metricScope"]), (60, resource["id"], "Resource"))
        self.assertFalse(usage["requestable"])

    def test_incomplete_cosmos_discovery_is_a_gap_not_an_empty_account_count(self):
        for account in ({}, {"id": f"/subscriptions/{SUB}/resourceGroups/rg/providers/Microsoft.DocumentDB/databaseAccounts/demo"},
                        {"id": "/subscriptions/other/resourceGroups/rg/providers/Microsoft.DocumentDB/databaseAccounts/demo",
                         "location": "eastus"}):
            def azure(*args):
                return [account] if args[:2] == ("cosmosdb", "list") else []
            with patch("app.az", side_effect=azure):
                result = self.app.quotas({**SCOPE, "provider": "Microsoft.DocumentDB"})
            self.assertFalse(any(r["name"] == "inventory-databaseAccounts" for r in result["rows"]))
            self.assertIn("Cosmos account discovery failed", result["warning"])

    def test_incomplete_or_cross_subscription_inventory_is_not_a_zero_count(self):
        for resource in ({}, {"id": "/subscriptions/other/resources/name", "type": "Microsoft.Cache/redis", "location": "eastus"}):
            with patch("app.az", return_value=[resource]):
                with self.assertRaises(app.AppError):
                    self.app.paas.inventory({**SCOPE, "provider": "Microsoft.Cache"}, "redis")

    def test_service_failures_keep_coverage_visible_and_cross_scope_nextlinks_are_rejected(self):
        context = {**SCOPE, "provider": "Microsoft.Sql"}
        def azure(*args):
            if args[0] == "quota":
                raise app.AppError("Unsupported", 502)
            if args[0] == "rest":
                return {"value": [], "nextLink": "https://example.com/steal"}
            raise app.AppError("Inventory forbidden", 502)
        with patch("app.az", side_effect=azure) as command:
            result = self.app.quotas(context)
        self.assertEqual(sum(c.args[0] == "rest" for c in command.call_args_list), 1)
        self.assertEqual(result["rows"][0]["measurementKind"], "Coverage gap")
        self.assertIsNone(result["rows"][0]["limit"])
        self.assertIn("pagination", result["warning"])

    def test_unsupported_probe_is_reused_only_within_the_same_job(self):
        def azure(*args):
            if args[0] == "quota":
                raise app.AppError("BadRequest: unsupported", 502)
            return []
        with patch("app.az", side_effect=azure) as command:
            with command_context(job_id="first"):
                self.app.quotas({**SCOPE, "provider": "Microsoft.Cache"})
                self.app.quotas({**SCOPE, "provider": "Microsoft.Cache", "region": "westus"})
            with command_context(job_id="second"):
                self.app.quotas({**SCOPE, "provider": "Microsoft.Cache"})
        self.assertEqual(sum(c.args[0] == "quota" for c in command.call_args_list), 2)

    def test_cancelled_inventory_does_not_schedule_service_calls(self):
        event = threading.Event()
        event.set()
        with patch("app.az") as command, command_context(cancel=event):
            with self.assertRaises(ReportCancelled):
                self.app.paas.read({**SCOPE, "provider": "Microsoft.Cache"})
        command.assert_not_called()

    def test_read_only_rows_cannot_enter_increase_batch_and_native_recheck_is_preserved(self):
        for changes in ({"source": "Microsoft.Sql usage API"}, {"measurementKind": "Inventory"}):
            with patch("app.az") as command, self.assertRaises(app.AppError):
                self.app.start_batch({"confirmed": True, "items": [request(**changes)]})
            command.assert_not_called()

    def test_encoded_service_url_uses_native_process_without_shell(self):
        process = Mock(returncode=0)
        process.communicate.return_value = ('{"value":[]}', "")
        url = f"https://management.azure.com/subscriptions/{SUB}/resourceGroups/rg%20space/usages?api-version=2025-01-01&page=2"
        with patch("app.shutil.which", return_value="az.exe"), patch("app.subprocess.Popen", return_value=process) as start:
            app.az("rest", "--method", "get", "--url", url)
        self.assertFalse(start.call_args.kwargs["shell"])
        self.assertIn(url, start.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
