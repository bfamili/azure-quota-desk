import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import app
import excel
from reporting import ReportError
from test_app import SUB, quota


SUB2 = "00000000-0000-0000-0000-000000000002"
SUB3 = "00000000-0000-0000-0000-000000000003"
NS = {"s": excel.NS}


def sheet_rows(content, sheet_number):
    with ZipFile(content) as archive:
        root = ET.fromstring(archive.read(f"xl/worksheets/sheet{sheet_number}.xml"))
        return [
            [cell.find("s:is/s:t", NS).text if cell.get("t") == "inlineStr"
             else cell.findtext("s:v", default=None, namespaces=NS) for cell in row]
            for row in root.findall("s:sheetData/s:row", NS)
        ]


class ExcelTests(unittest.TestCase):
    def test_real_workbook_keeps_numbers_unknowns_unicode_and_formula_text_safe(self):
        output = io.BytesIO()
        excel.write_workbook(output, [
            ("Quotas", ["Name", "Usage", "Limit", "Message"],
             [["=HYPERLINK(\"bad\")", 0, None, "A&B <test>\x00\nSoutheast Asia →"], ["@test", 92, 250, ""]]),
        ])
        output.seek(0)
        with ZipFile(output) as archive:
            for filename in archive.namelist():
                ET.fromstring(archive.read(filename))
            root = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            self.assertEqual(root.findall(".//s:f", NS), [])
            self.assertIsNotNone(root.find("s:autoFilter", NS))
            self.assertIsNotNone(root.find("s:sheetViews/s:sheetView/s:pane", NS))
        rows = sheet_rows(output, 1)
        self.assertEqual(rows[1][0], '=HYPERLINK("bad")')
        self.assertEqual(rows[1][1:3], ["0", None])
        self.assertEqual(rows[1][3], "A&B <test>\nSoutheast Asia →")
        self.assertEqual(rows[2][1:3], ["92", "250"])

    def test_large_reports_split_without_dropping_rows_and_include_empty_sheets(self):
        output = io.BytesIO()
        with patch("excel.MAX_ROWS", 3):
            excel.write_workbook(output, [
                ("Quotas", ["Name"], ([f"quota-{i}"] for i in range(5))),
                ("Errors", ["Message"], []),
            ])
        with ZipFile(output) as archive:
            workbook = ET.fromstring(archive.read("xl/workbook.xml"))
            self.assertEqual([s.get("name") for s in workbook.find("s:sheets", NS)],
                             ["Quotas", "Quotas 2", "Quotas 3", "Errors"])
        self.assertEqual(
            [row[0] for i in (1, 2, 3) for row in sheet_rows(output, i)[1:]],
            [f"quota-{i}" for i in range(5)],
        )
        self.assertEqual(sheet_rows(output, 4), [["Message"]])


class ReportingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = app.QuotaApp(Path(self.temp.name) / "reports.sqlite3")

    def subscriptions(self):
        return [
            {"id": SUB, "name": "=Subscription one", "state": "Enabled", "tenantId": "tenant-one"},
            {"id": SUB2, "name": "Subscription two", "state": "Enabled", "tenantId": "tenant-two"},
            {"id": SUB3, "name": "Disabled subscription", "state": "Disabled", "tenantId": "tenant-two"},
        ]

    def catalog(self, subscription):
        return {
            "regions": [{"name": "eastus", "label": "East US"}] if subscription == SUB else [
                {"name": "southeastasia", "label": "Southeast Asia"}, {"name": "global", "label": "Global"}],
            "providers": ["Microsoft.Compute", "Microsoft.Custom"],
        }

    def wait_for_report(self):
        self.assertTrue(self.app.reports.run_lock.acquire(timeout=10), "Report did not finish")
        self.app.reports.run_lock.release()
        return self.app.reports.list()[0]

    def test_full_report_uses_each_subscription_catalog_and_keeps_partial_errors(self):
        visited = []

        def quotas(context):
            visited.append(context.copy())
            if context["provider"] == "Microsoft.Custom":
                raise app.AppError("Unsupported quota provider in this scope.", 502)
            return {
                "rows": [app.quota_row(quota(), {"usages": {"value": 8}}, context)],
                "warning": "Usage source warning" if context["region"] == "global" else None,
            }

        with patch.object(self.app, "subscriptions", side_effect=self.subscriptions), \
                patch.object(self.app, "catalog", side_effect=self.catalog), \
                patch.object(self.app, "quotas", side_effect=quotas), patch("app.az") as command:
            started = self.app.reports.start({"subscriptions": "all", "providers": "all"})
            meta = self.wait_for_report()
        command.assert_not_called()
        self.assertEqual(meta["status"], "Completed with gaps")
        self.assertEqual((meta["subscriptions"], meta["subscriptionsDone"]), (3, 3))
        self.assertEqual((meta["totalScopes"], meta["completedScopes"], meta["quotaCount"]), (6, 6, 3))
        self.assertEqual({r["region"] for r in visited if r["subscription"] == SUB}, {"eastus"})
        self.assertEqual({r["region"] for r in visited if r["subscription"] == SUB2}, {"southeastasia", "global"})
        self.assertTrue(all(r["subscription"] != SUB3 for r in visited))
        output = io.BytesIO()
        self.app.reports.workbook(started["id"], output)
        rows = sheet_rows(output, 3)
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[1][8:12], ["8", "10", "2", "80.0"])
        self.assertTrue(all(row[rows[0].index("Collected UTC")] for row in rows[1:]))
        self.assertIn("Disabled subscription", str(sheet_rows(output, 5)))
        self.assertIn("Unsupported quota provider", str(sheet_rows(output, 5)))
        self.assertIn("Microsoft.Custom", str(sheet_rows(output, 6)))
        restarted = app.QuotaApp(self.app.database)
        self.assertEqual(restarted.reports.list()[0]["quotaCount"], 3)

    def test_missing_registration_blocks_remaining_scopes_without_repeated_calls(self):
        with patch.object(self.app, "subscriptions", return_value=self.subscriptions()[:1]), \
                patch.object(self.app, "catalog", side_effect=self.catalog), \
                patch.object(self.app, "quotas", side_effect=app.AppError(
                    "(MissingRegistrationForResourceProvider) Microsoft.Quota is not registered.", 502
                )) as quotas:
            self.app.reports.start({})
            meta = self.wait_for_report()
        self.assertEqual(quotas.call_count, 1)
        self.assertEqual((meta["completedScopes"], meta["totalScopes"], meta["blockedScopes"]), (2, 2, 1))
        output = io.BytesIO()
        self.app.reports.workbook(meta["id"], output)
        self.assertIn("Blocked", str(sheet_rows(output, 4)))
        self.assertEqual(meta["status"], "Completed with gaps")

    def test_cancel_stops_scheduling_and_retains_downloadable_partial_results(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def quotas(context):
            entered.set()
            release.wait(timeout=10)
            return {"rows": [app.quota_row(quota(), None, context)], "warning": None}

        with patch.object(self.app, "subscriptions", return_value=self.subscriptions()[:1]), \
                patch.object(self.app, "catalog", side_effect=self.catalog), \
                patch.object(self.app, "quotas", side_effect=quotas):
            job = self.app.reports.start({})
            self.assertTrue(entered.wait(timeout=5))
            with self.assertRaises(ReportError) as caught:
                self.app.reports.start({})
            self.assertEqual(caught.exception.status, 409)
            cancelled = self.app.reports.cancel(job["id"])
            self.assertEqual(cancelled["status"], "Cancelling")
            partial = io.BytesIO()
            self.app.reports.workbook(job["id"], partial)
            self.assertEqual(len(sheet_rows(partial, 3)), 1)
            release.set()
            meta = self.wait_for_report()
        self.assertEqual(meta["status"], "Cancelled")
        self.assertEqual(meta["completedScopes"], 1)
        self.assertLess(meta["completedScopes"], meta["totalScopes"])
        output = io.BytesIO()
        self.app.reports.workbook(job["id"], output)
        self.assertEqual(len(sheet_rows(output, 3)), 2)

    def test_missing_quota_registration_does_not_block_independent_paas_readers(self):
        visited = []
        def quotas(context):
            visited.append((context["provider"], context["region"]))
            if context["provider"] != "Microsoft.Sql":
                raise app.AppError("MissingRegistration: Microsoft.Quota is not registered.", 502)
            return {"rows": [self.app.paas.row(context, "ServerQuota", "SQL server quota", 1, 100)], "warning": None}
        catalog = {"regions": [{"name": region, "label": region} for region in ("eastus", "westus")],
                   "providers": ["Microsoft.Compute", "Microsoft.Network", "Microsoft.Sql"]}
        with patch.object(self.app, "subscriptions", return_value=self.subscriptions()[:1]), \
                patch.object(self.app, "catalog", return_value=catalog), \
                patch.object(self.app, "quotas", side_effect=quotas):
            self.app.reports.start({"subscriptions": [SUB], "regions": ["eastus", "westus"],
                                    "providers": ["Microsoft.Compute", "Microsoft.Network", "Microsoft.Sql"]})
            meta = self.wait_for_report()
        self.assertEqual(visited[0], ("Microsoft.Compute", "eastus"))
        self.assertEqual(set(visited[1:]), {("Microsoft.Sql", "eastus"), ("Microsoft.Sql", "westus")})
        self.assertEqual((meta["completedScopes"], meta["totalScopes"], meta["blockedScopes"], meta["quotaCount"]),
                         (6, 6, 3, 2))
        self.assertEqual(meta["status"], "Completed with gaps")

    def test_catalog_errors_and_selected_subscription_mode_do_not_claim_success(self):
        with patch.object(self.app, "subscriptions", side_effect=self.subscriptions), \
                patch.object(self.app, "catalog", side_effect=app.AppError("Forbidden", 502)) as catalog:
            self.app.reports.start({"subscriptions": [SUB2], "providers": "common"})
            meta = self.wait_for_report()
        catalog.assert_called_once_with(SUB2)
        self.assertEqual(meta["status"], "Completed with gaps")
        self.assertEqual(meta["subscriptions"], 1)
        self.assertEqual(meta["quotaCount"], 0)
        output = io.BytesIO()
        self.app.reports.workbook(meta["id"], output)
        self.assertIn("Forbidden", str(sheet_rows(output, 5)))

    def test_restart_marks_active_report_interrupted_and_preserves_partial_data(self):
        meta = {"id": "test", "status": "Running", "quotaCount": 1}
        with self.app.db() as db:
            db.execute("INSERT INTO reports VALUES (?,?)", ("test", json.dumps(meta)))
        self.app.reports.store_subscription("test", self.subscriptions()[0], reportStatus="Scanning")
        with patch("app.az") as command:
            restarted = app.QuotaApp(self.app.database)
        self.assertEqual(restarted.reports.list()[0]["status"], "Interrupted")
        output = io.BytesIO()
        restarted.reports.workbook("test", output)
        self.assertIn("Interrupted", str(sheet_rows(output, 5)))
        command.assert_not_called()

    def test_invalid_report_inputs_and_unknown_download(self):
        for data in ({"providers": "anything"}, {"subscriptions": []}, {"subscriptions": ["bad"]},
                     {"regions": []}, {"regions": ["eastus;bad"]}, {"providers": []},
                     {"providers": ["Microsoft.Compute&bad"]}, {"kind": "bad"}, {"quotaFilter": 10}):
            with self.subTest(data=data), self.assertRaises(ReportError):
                self.app.reports.start(data)
        with self.assertRaises(ReportError) as caught:
            self.app.reports.workbook("unknown", io.BytesIO())
        self.assertEqual(caught.exception.status, 404)

    def test_selected_scope_never_queries_other_subscriptions_regions_or_providers(self):
        visited = []
        with patch.object(self.app, "subscriptions", side_effect=self.subscriptions), \
                patch.object(self.app, "catalog", side_effect=self.catalog) as catalog, \
                patch.object(self.app, "quotas", side_effect=lambda c: visited.append(c) or {"rows": [], "warning": None}):
            self.app.reports.start({"subscriptions": [SUB2], "regions": ["southeastasia"],
                                    "providers": ["Microsoft.Compute"], "kind": "scan"})
            meta = self.wait_for_report()
        catalog.assert_called_once_with(SUB2)
        self.assertEqual(len(visited), 1)
        self.assertEqual((visited[0]["subscription"], visited[0]["region"], visited[0]["provider"]),
                         (SUB2, "southeastasia", "Microsoft.Compute"))
        self.assertEqual((meta["plannedScopes"], meta["completedScopes"]), (1, 1))

    def test_unavailable_selected_region_is_reported_without_expanding_or_querying(self):
        with patch.object(self.app, "subscriptions", side_effect=self.subscriptions), \
                patch.object(self.app, "catalog", side_effect=self.catalog), \
                patch.object(self.app, "quotas") as quotas:
            self.app.reports.start({"subscriptions": [SUB], "regions": ["southeastasia"],
                                    "providers": ["Microsoft.Compute"]})
            meta = self.wait_for_report()
        quotas.assert_not_called()
        result = self.app.reports.results(meta["id"], {})
        self.assertEqual(result["issues"][0]["status"], "Unavailable")
        self.assertEqual(meta["status"], "Completed with gaps")

    def test_result_pagination_filters_and_utilization_do_not_load_every_row(self):
        def quotas(context):
            rows = []
            for i in range(230):
                row = app.quota_row(quota(name=f"quota-{i}"), {"usages": {"value": 8 if i % 2 == 0 else 0}}, context)
                row["label"] = "literal_% quota" if i == 0 else f"Quota {i}"
                rows.append(row)
            return {"rows": rows, "warning": None}

        with patch.object(self.app, "subscriptions", return_value=self.subscriptions()[:1]), \
                patch.object(self.app, "catalog", side_effect=self.catalog), \
                patch.object(self.app, "quotas", side_effect=quotas):
            self.app.reports.start({"subscriptions": [SUB], "regions": ["eastus"], "providers": ["Microsoft.Compute"]})
            meta = self.wait_for_report()
        page = self.app.reports.results(meta["id"], {"offset": 100, "limit": 100})
        self.assertEqual((page["total"], len(page["rows"]), page["highCount"]), (230, 100, 115))
        self.assertEqual(page["rows"][0]["name"], "quota-100")
        literal = self.app.reports.results(meta["id"], {"q": "_%"})
        self.assertEqual(literal["total"], 1)
        self.assertEqual(self.app.reports.results(meta["id"], {"high": "1"})["total"], 115)
        with self.assertRaises(ReportError):
            self.app.reports.results(meta["id"], {"offset": -1})

    def test_cosmos_fallback_records_counts_with_unknown_limits_and_coverage_warning(self):
        with patch.object(self.app, "subscriptions", return_value=self.subscriptions()[:1]), \
                patch.object(self.app, "catalog", side_effect=self.catalog), \
                patch("app.az", side_effect=lambda *args: [] if args[0] == "cosmosdb" else
                      (_ for _ in ()).throw(app.AppError("BadRequest: unsupported", 502))) as command:
            self.app.reports.start({"subscriptions": [SUB], "regions": ["eastus"],
                                    "providers": ["Microsoft.DocumentDB"]})
            meta = self.wait_for_report()
        result = self.app.reports.results(meta["id"], {})
        self.assertEqual(meta["status"], "Completed with gaps")
        self.assertEqual((meta["completedScopes"], meta["quotaCount"]), (1, 1))
        self.assertEqual(result["rows"][0]["measurementKind"], "Inventory")
        self.assertIsNone(result["rows"][0]["limit"])
        self.assertEqual(command.call_args_list[0].args[:2], ("quota", "list"))
        output = io.BytesIO()
        self.app.reports.workbook(meta["id"], output)
        self.assertIn("Data source", sheet_rows(output, 3)[0])
        self.assertIn("ARM resource inventory", sheet_rows(output, 3)[1])

    def test_quota_name_filter_limits_exported_rows_without_claiming_an_empty_api(self):
        def quotas(context):
            return {"rows": [app.quota_row(quota(name="cores"), None, context),
                             app.quota_row(quota(name="other"), None, context)], "warning": None}
        with patch.object(self.app, "subscriptions", return_value=self.subscriptions()[:1]), \
                patch.object(self.app, "catalog", side_effect=self.catalog), \
                patch.object(self.app, "quotas", side_effect=quotas):
            self.app.reports.start({"subscriptions": [SUB], "regions": ["eastus"],
                                    "providers": ["Microsoft.Compute"], "quotaFilter": "cores"})
            meta = self.wait_for_report()
        result = self.app.reports.results(meta["id"], {})
        self.assertEqual(meta["status"], "Completed")
        self.assertEqual([r["name"] for r in result["rows"]], ["cores"])

    def test_informational_countdowns_have_no_utilization_in_alerts_or_excel(self):
        def quotas(context):
            rows = self.app.paas.usage_rows(
                [{"name": "SubscriptionFreeDatabaseDaysLeft", "properties": {"currentValue": 365, "limit": 365}},
                 {"name": "ServerQuota", "properties": {"currentValue": 90, "limit": 100}}],
                context, "SQL")
            return {"rows": rows, "warning": None}
        with patch.object(self.app, "subscriptions", return_value=self.subscriptions()[:1]), \
                patch.object(self.app, "catalog", side_effect=self.catalog), \
                patch.object(self.app, "quotas", side_effect=quotas):
            self.app.reports.start({"subscriptions": [SUB], "regions": ["eastus"], "providers": ["Microsoft.Sql"]})
            meta = self.wait_for_report()
        high = self.app.reports.results(meta["id"], {"high": "1"})
        self.assertEqual((high["highCount"], high["total"]), (1, 1))
        self.assertEqual(high["rows"][0]["name"], "ServerQuota")
        output = io.BytesIO()
        self.app.reports.workbook(meta["id"], output)
        rows = sheet_rows(output, 3)
        self.assertEqual(rows[1][10:12], [None, None])
        self.assertEqual(rows[2][10:12], ["10", "90.0"])


if __name__ == "__main__":
    unittest.main()
