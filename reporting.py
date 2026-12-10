from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
import json
import re
import threading
import uuid

from excel import write_workbook
from paas import SERVICES


COMMON_PROVIDERS = [
    "Microsoft.Compute", "Microsoft.Network", "Microsoft.App",
    "Microsoft.Storage", "Microsoft.MachineLearningServices",
]
ACTIVE = ("Queued", "Running", "Cancelling")


def now():
    return datetime.now(timezone.utc).isoformat()


class ReportError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class ReportCancelled(ReportError):
    pass


class Reports:
    def __init__(self, owner):
        self.owner = owner
        self.run_lock = threading.Lock()
        self.progress_lock = threading.Lock()
        self.cancel_event = threading.Event()
        self.active_id = None
        with owner.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS reports (id TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS report_subscriptions
                    (report_id TEXT, subscription TEXT, data TEXT, PRIMARY KEY(report_id, subscription));
                CREATE TABLE IF NOT EXISTS report_scopes (id INTEGER PRIMARY KEY, report_id TEXT, data TEXT);
                CREATE INDEX IF NOT EXISTS report_scopes_job ON report_scopes(report_id);
                CREATE TABLE IF NOT EXISTS report_quotas (id INTEGER PRIMARY KEY, report_id TEXT, data TEXT);
                CREATE INDEX IF NOT EXISTS report_quotas_job ON report_quotas(report_id);
            """)
            for report_id, raw in db.execute("SELECT id, data FROM reports").fetchall():
                meta = json.loads(raw)
                if meta["status"] in ACTIVE:
                    meta.update(status="Interrupted", finished=now(),
                                message="Application stopped. Download the partial report or start a new report.")
                    db.execute("UPDATE reports SET data=? WHERE id=?", (json.dumps(meta), report_id))
                    for subscription, sub_raw in db.execute(
                        "SELECT subscription,data FROM report_subscriptions WHERE report_id=?", (report_id,)
                    ).fetchall():
                        sub = json.loads(sub_raw)
                        if sub.get("reportStatus") == "Scanning":
                            sub.update(reportStatus="Interrupted", message="Application stopped before all scopes were scanned.")
                            db.execute("UPDATE report_subscriptions SET data=? WHERE report_id=? AND subscription=?",
                                       (json.dumps(sub), report_id, subscription))

    def list(self):
        with self.owner.db() as db:
            return [json.loads(row[0]) for row in db.execute(
                "SELECT data FROM reports ORDER BY rowid DESC LIMIT 20"
            )]

    def get(self, report_id, db=None):
        if db is None:
            with self.owner.db() as connection:
                return self.get(report_id, connection)
        row = db.execute("SELECT data FROM reports WHERE id=?", (report_id,)).fetchone()
        if not row:
            raise ReportError("Report not found.", 404)
        return json.loads(row[0])

    def update(self, meta, **changes):
        meta.update(changes)
        with self.owner.db() as db:
            db.execute("UPDATE reports SET data=? WHERE id=?", (json.dumps(meta), meta["id"]))

    def start(self, data):
        subscriptions = data.get("subscriptions", "all")
        providers = data.get("providers", "all")
        regions = data.get("regions", "all")
        kind = data.get("kind", "report")
        quota_filter = data.get("quotaFilter", "")
        if kind not in ("scan", "report") or not isinstance(quota_filter, str) or len(quota_filter) > 200:
            raise ReportError("Invalid job type or quota filter.")
        if providers not in ("all", "common") and not isinstance(providers, list):
            raise ReportError("Choose providers or an explicit provider mode.")
        for values, pattern, label in (
            (providers, r"Microsoft\.[A-Za-z0-9.]+", "providers"),
            (regions, r"[a-z0-9]+", "regions"),
        ):
            if isinstance(values, list):
                if not values or any(not isinstance(v, str) or not re.fullmatch(pattern, v) for v in values):
                    raise ReportError(f"Select valid {label}.")
            elif label == "regions" and values != "all":
                raise ReportError("Choose regions or all regions.")
        providers = list(dict.fromkeys(providers)) if isinstance(providers, list) else providers
        regions = list(dict.fromkeys(regions)) if isinstance(regions, list) else regions
        if subscriptions != "all":
            if not isinstance(subscriptions, list) or not subscriptions:
                raise ReportError("Select at least one subscription or choose all subscriptions.")
            try:
                subscriptions = list(dict.fromkeys(str(uuid.UUID(item)) for item in subscriptions))
            except (ValueError, TypeError, AttributeError):
                raise ReportError("Invalid report subscription ID.") from None
        if not self.run_lock.acquire(blocking=False):
            raise ReportError("A load/report job is already running. Open Jobs & progress to stop it or wait.", 409)
        self.cancel_event.clear()
        report_id = str(uuid.uuid4())
        meta = {
            "id": report_id, "created": now(), "status": "Queued", "finished": None,
            "settings": {"subscriptions": subscriptions, "providers": providers, "regions": regions,
                         "kind": kind, "quotaFilter": quota_filter.strip()},
            "subscriptions": 0, "subscriptionsDone": 0, "totalScopes": 0, "completedScopes": 0,
            "quotaCount": 0, "issueCount": 0, "blockedScopes": 0,
            "message": "Discovering subscriptions and per-subscription regions.",
            "plannedScopes": len(subscriptions) * len(providers) * len(regions)
            if all(isinstance(v, list) for v in (subscriptions, providers, regions)) else None,
        }
        try:
            with self.owner.db() as db:
                db.execute("INSERT INTO reports VALUES (?,?)", (report_id, json.dumps(meta)))
            self.active_id = report_id
            threading.Thread(target=self.run, args=(meta,), daemon=True).start()
        except Exception:
            self.active_id = None
            self.run_lock.release()
            raise
        return meta

    def cancel(self, report_id):
        with self.progress_lock:
            meta = self.get(report_id)
            if report_id != self.active_id or meta["status"] not in ACTIVE:
                raise ReportError("This report is not running.", 409)
            self.cancel_event.set()
            self.update(meta, status="Cancelling", message="Cancelling queued work and stopping in-flight read commands.")
        return meta

    def store_subscription(self, report_id, subscription, **extra):
        data = {**subscription, **extra}
        with self.owner.db() as db:
            db.execute("INSERT OR REPLACE INTO report_subscriptions VALUES (?,?,?)",
                       (report_id, subscription["id"], json.dumps(data)))

    def store_scope(self, meta, context, status, message="", rows=(), affected=1):
        with self.progress_lock:
            record = {**context, "status": status, "message": message,
                      "quotaCount": len(rows), "affectedScopes": affected, "capturedAt": now()}
            for row in rows:
                row["capturedAt"] = record["capturedAt"]
            meta["completedScopes"] += affected
            meta["quotaCount"] += len(rows)
            meta["issueCount"] += status != "Read"
            if status == "Blocked":
                meta["blockedScopes"] += affected
            meta["message"] = f"{context['subscriptionName']} / {context['provider']} / {context['region']}"
            if self.cancel_event.is_set():
                meta["status"] = "Cancelling"
            with self.owner.db() as db:
                db.execute("INSERT INTO report_scopes(report_id,data) VALUES (?,?)", (meta["id"], json.dumps(record)))
                db.executemany("INSERT INTO report_quotas(report_id,data) VALUES (?,?)",
                               ((meta["id"], json.dumps(row)) for row in rows))
                db.execute("UPDATE reports SET data=? WHERE id=?", (json.dumps(meta), meta["id"]))

    def read_scope(self, meta, context):
        try:
            context = context.copy()
            unavailable = context.pop("_unavailable", "")
            if unavailable:
                self.store_scope(meta, context, "Unavailable", unavailable)
                return None
            with self.owner.command_context(meta["id"], self.cancel_event):
                result = self.owner.quotas(context)
            message = result.get("warning") or ""
            status = "Warning" if message else "Read" if result["rows"] else "Empty"
            if status == "Empty":
                message = "Azure returned no quota entries. This does not mean unlimited capacity or complete service coverage."
            rows = result["rows"]
            needle = meta["settings"].get("quotaFilter", "").casefold()
            if needle:
                rows = [r for r in rows if needle in f"{r.get('label', '')} {r.get('name', '')}".casefold()]
                if not message:
                    message = f"Quota filter matched {len(rows)} of {len(result['rows'])} discovered quotas."
            self.store_scope(meta, context, status, message, rows)
            return None
        except ReportCancelled as error:
            self.store_scope(meta, context, "Cancelled", str(error))
            return str(error)
        except Exception as error:
            self.store_scope(meta, context, "Error", str(error))
            return str(error)

    def run(self, meta):
        with self.owner.command_context(meta["id"], self.cancel_event):
            self._run(meta)

    def _run(self, meta):
        try:
            self.update(meta, status="Running")
            subscriptions = self.owner.subscriptions()
            if not subscriptions:
                raise ReportError("No accessible subscriptions were returned. Sign in with az login and reconnect.")
            requested = meta["settings"]["subscriptions"]
            if requested != "all":
                missing = set(requested) - {s["id"] for s in subscriptions}
                if missing:
                    raise ReportError("Some selected subscriptions are no longer accessible. Reconnect and start a new report.")
                subscriptions = [s for s in subscriptions if s["id"] in requested]
            self.update(meta, subscriptions=len(subscriptions))
            for subscription in subscriptions:
                self.store_subscription(meta["id"], subscription, reportStatus="Not scanned")
            for subscription in subscriptions:
                if self.cancel_event.is_set():
                    break
                if subscription.get("state") != "Enabled":
                    self.store_subscription(meta["id"], subscription, reportStatus="Skipped",
                                            message="Subscription is not enabled; quotas were not queried.")
                    meta["issueCount"] += 1
                    meta["subscriptionsDone"] += 1
                    self.update(meta)
                    continue
                self.update(meta, message=f"Discovering regions and providers for {subscription['name']}")
                try:
                    catalog = self.owner.catalog(subscription["id"])
                    requested_regions = meta["settings"].get("regions", "all")
                    available_regions = {r["name"]: r for r in catalog["regions"]}
                    regions = catalog["regions"] if requested_regions == "all" else [
                        available_regions.get(r, {"name": r, "label": r}) for r in requested_regions
                    ]
                    requested_providers = meta["settings"]["providers"]
                    providers = (COMMON_PROVIDERS if requested_providers == "common" else
                                 catalog["providers"] if requested_providers == "all" else requested_providers)
                    providers = list(dict.fromkeys(providers))
                    providers.sort(key=lambda p: (p not in COMMON_PROVIDERS, p))
                    count = len(regions) * len(providers)
                    if not count:
                        raise ReportError("Azure returned no regions or providers; no complete coverage can be claimed.")
                    self.update(meta, totalScopes=meta["totalScopes"] + count)
                    self.store_subscription(
                        meta["id"], subscription, reportStatus="Scanning", regions=regions,
                        providers=providers, regionCount=len(regions), providerCount=len(providers),
                    )
                    contexts = iter(
                        {"subscription": subscription["id"], "subscriptionName": subscription["name"],
                         "tenantId": subscription.get("tenantId"), "provider": provider,
                         "region": region["name"], "regionLabel": region["label"],
                         "_unavailable": "Selected region is not advertised for this subscription; not queried."
                         if region["name"] not in available_regions else
                         "Selected provider is not in this subscription's catalog; not queried."
                         if provider not in set(catalog["providers"]) | set(COMMON_PROVIDERS) | set(SERVICES) else ""}
                        for provider in providers for region in regions
                    )
                    first = next(contexts)
                    error = self.read_scope(meta, first)
                    missing_registration = bool(error and "MissingRegistration" in error and "Microsoft.Quota" in error)
                    fallback_count = 0
                    if missing_registration:
                        fallback_count = len(regions) * sum(provider in SERVICES for provider in providers)
                        fallback_count -= int(first["provider"] in SERVICES)
                        blocked = count - 1 - fallback_count
                        if blocked:
                            self.store_scope(
                                meta, {**first, "region": "*", "regionLabel": "All remaining regions", "provider": "*"},
                                "Blocked", "Remaining quota-only scopes were not queried: Microsoft.Quota registration is missing. Service-specific fallbacks may continue. " + error,
                                affected=blocked,
                            )
                        contexts = (context for context in contexts if context["provider"] in SERVICES)
                    if not missing_registration or fallback_count:
                        # Submit at most two futures, rather than queueing millions
                        # of combinations for an exhaustive account-wide report.
                        with ThreadPoolExecutor(max_workers=2) as pool:
                            pending = set()
                            exhausted = False
                            while pending or not exhausted:
                                while len(pending) < 2 and not exhausted and not self.cancel_event.is_set():
                                    context = next(contexts, None)
                                    if context is None:
                                        exhausted = True
                                    else:
                                        pending.add(pool.submit(self.read_scope, meta, context))
                                if self.cancel_event.is_set():
                                    exhausted = True
                                if pending:
                                    done, pending = wait(pending, return_when=FIRST_COMPLETED)
                                    for future in done:
                                        future.result()
                        status = "Cancelled" if self.cancel_event.is_set() else "Scanned"
                    else:
                        status = "Blocked"
                    self.store_subscription(
                        meta["id"], subscription, reportStatus=status, regions=regions,
                        providers=providers, regionCount=len(regions), providerCount=len(providers),
                    )
                except ReportCancelled:
                    self.store_subscription(meta["id"], subscription, reportStatus="Cancelled",
                                            message="Cancelled during catalog discovery.")
                    break
                except Exception as error:
                    self.store_subscription(meta["id"], subscription, reportStatus="Error", message=str(error))
                    meta["issueCount"] += 1
                meta["subscriptionsDone"] += 1
                self.update(meta)
            status = "Cancelled" if self.cancel_event.is_set() else "Completed with gaps" if meta["issueCount"] else "Completed"
            self.update(meta, status=status, finished=now(),
                        message="Partial results available." if status == "Cancelled" else
                        "Report ready. Review scope coverage and errors; unsupported services are not unlimited.")
        except Exception as error:
            self.update(meta, status="Cancelled" if self.cancel_event.is_set() else "Failed",
                        finished=now(), message=str(error))
        finally:
            self.active_id = None
            self.run_lock.release()

    def results(self, report_id, params):
        offset, limit = int(params.get("offset", 0)), int(params.get("limit", 100))
        if offset < 0 or not 1 <= limit <= 200:
            raise ReportError("Invalid result page.")
        query = str(params.get("q", ""))[:200].strip()
        high = """(json_extract(data,'$.utilizationApplicable') IS NOT 0 AND
                   json_extract(data,'$.usage') IS NOT NULL AND
                   ((json_extract(data,'$.limit') > 0 AND
                     json_extract(data,'$.usage') >= 0.8 * json_extract(data,'$.limit'))
                    OR (json_extract(data,'$.limit') = 0 AND json_extract(data,'$.usage') > 0)))"""
        where, values = "report_id=?", [report_id]
        if query:
            escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            fields = ("label", "name", "subscriptionName", "subscription", "provider", "region", "regionLabel",
                      "source", "measurementKind", "resourceName")
            where += " AND (" + " OR ".join(f"json_extract(data,'$.{field}') LIKE ? ESCAPE '\\'" for field in fields) + ")"
            values += [f"%{escaped}%"] * len(fields)
        if params.get("high") == "1":
            where += f" AND {high}"
        with self.owner.db() as db:
            meta = self.get(report_id, db)
            total = db.execute(f"SELECT count(*) FROM report_quotas WHERE {where}", values).fetchone()[0]
            count, high_count = db.execute(
                f"SELECT count(*),sum(CASE WHEN {high} THEN 1 ELSE 0 END) FROM report_quotas WHERE report_id=?",
                (report_id,),
            ).fetchone()
            rows = [json.loads(r[0]) for r in db.execute(
                f"SELECT data FROM report_quotas WHERE {where} ORDER BY id LIMIT ? OFFSET ?", (*values, limit, offset)
            )]
            issues = [json.loads(r[0]) for r in db.execute(
                "SELECT data FROM report_scopes WHERE report_id=? AND json_extract(data,'$.status') != 'Read' ORDER BY id DESC LIMIT 50",
                (report_id,),
            )]
            for raw, in db.execute("SELECT data FROM report_subscriptions WHERE report_id=?", (report_id,)):
                sub = json.loads(raw)
                status = sub.get("reportStatus")
                if status in ("Error", "Skipped", "Cancelled", "Interrupted") or (
                    status == "Not scanned" and meta["status"] not in ACTIVE
                ):
                    issues.insert(0, {
                        "subscription": sub["id"], "subscriptionName": sub["name"],
                        "provider": "*", "region": "*", "status": status,
                        "message": sub.get("message") or "This subscription was not fully scanned.",
                    })
        return {"job": meta, "rows": rows, "total": total, "quotaCount": count,
                "highCount": high_count or 0, "offset": offset, "limit": limit, "issues": issues[:50]}

    def workbook(self, report_id, destination):
        with self.owner.db() as db:
            # WAL lets a report snapshot be exported while readers keep collecting.
            db.execute("BEGIN")
            meta = self.get(report_id, db)

            def records(table):
                for raw, in db.execute(f"SELECT data FROM {table} WHERE report_id=? ORDER BY rowid", (report_id,)):
                    yield json.loads(raw)

            summary = [(key, json.dumps(value) if isinstance(value, (dict, list)) else value)
                       for key, value in meta.items()]
            summary += [
                ("Coverage", "Only the subscriptions, regions, providers and quota-name filter in settings are included. Explicit selections are never expanded. All mode discovers catalogs per subscription; common mode covers five configured quota providers."),
                ("Completeness", "az quota is tried first, with read-only SQL regional usage, Cosmos account usage, ACR usage and PaaS inventory fallbacks. Inventory is not quota. Unsupported limits, errors and unscanned scopes are gaps, not unlimited quota."),
                ("Unknown values", "Blank numeric cells mean unknown or not returned, never zero or unlimited."),
                ("Point in time", "A long-running report is not an atomic snapshot of Azure. Each quota row includes its collection time in UTC."),
                ("Comparison key", "Subscription ID + provider + region code + data source + resource ID + metric name. Compare identical keys and metric scopes with Azure Portal."),
                ("PaaS scopes", "Cosmos account metrics are account-wide, not regional; SQL FreeLimitQuota is subscription-wide. Do not sum non-regional values across regions. Detailed Cosmos/ACR usage is capped at 25 resources per scope, with explicit partial-coverage warnings."),
                ("Informational values", "Remaining allowances and countdowns are not consumed quota. They have no available-capacity calculation or utilization percentage and are excluded from high-usage alerts."),
                ("Blocked scope rows", "An aggregate wildcard row represents remaining scopes blocked by missing Microsoft.Quota registration. Affected scopes is the count, not the number of Azure calls."),
                ("Permissions", "API eligibility is not proof of permission to request increases. Azure enforces your account's roles."),
                ("Common-mode providers", ", ".join(COMMON_PROVIDERS)),
            ]
            sub_headers = ["Subscription name", "Subscription ID", "Tenant ID", "Azure state",
                           "Report status", "Region count", "Provider count", "Message"]
            sub_rows = ([r.get("name"), r.get("id"), r.get("tenantId"), r.get("state"), r.get("reportStatus"),
                         r.get("regionCount"), r.get("providerCount"), r.get("message")] for r in records("report_subscriptions"))

            def quota_rows():
                for r in records("report_quotas"):
                    percent = (100 * r["usage"] / r["limit"]
                               if r.get("utilizationApplicable", True) and r.get("usage") is not None and r.get("limit", 0)
                               else None)
                    yield [r.get("subscriptionName"), r.get("subscription"), r.get("tenantId"),
                           r.get("provider"), r.get("regionLabel"), r.get("region"), r.get("label"),
                           r.get("name"), r.get("usage"), r.get("limit"), r.get("available"), percent,
                           r.get("unit"), "API eligible" if r.get("requestable") else "Not API eligible", r.get("capturedAt"),
                           r.get("source", "Microsoft.Quota"), r.get("measurementKind", "Quota"),
                           r.get("resourceName"), r.get("resourceId"), r.get("metricScope", "Regional"), r.get("message")]

            scope_headers = ["Subscription name", "Subscription ID", "Provider", "Region name", "Region code",
                             "Status", "Quota rows", "Affected scopes", "Collected UTC", "Message"]

            def scope_row(r):
                return [r.get("subscriptionName"), r.get("subscription"), r.get("provider"),
                        r.get("regionLabel"), r.get("region"), r.get("status"), r.get("quotaCount"),
                        r.get("affectedScopes"), r.get("capturedAt"), r.get("message")]

            def coverage_rows():
                for sub in records("report_subscriptions"):
                    for region in sub.get("regions", []):
                        yield [sub["name"], sub["id"], "Region", region["name"], region["label"]]
                    for provider in sub.get("providers", []):
                        yield [sub["name"], sub["id"], "Provider", provider, ""]

            def issues():
                for sub in records("report_subscriptions"):
                    if sub.get("reportStatus") in ("Error", "Skipped", "Not scanned", "Cancelled", "Scanning", "Interrupted"):
                        yield [sub["name"], sub["id"], "*", "*", "*", sub.get("reportStatus"),
                               None, None, None, sub.get("message") or "Not all scopes were scanned. See report status."]
                for record in records("report_scopes"):
                    if record["status"] != "Read":
                        yield scope_row(record)

            write_workbook(destination, [
                ("Summary", ["Field", "Value"], summary),
                ("Subscriptions", sub_headers, sub_rows),
                ("Quotas", ["Subscription name", "Subscription ID", "Tenant ID", "Provider", "Region name",
                            "Region code", "Quota name", "Quota resource name", "Usage", "Limit",
                            "Available", "Usage (%)", "Unit", "Request eligibility", "Collected UTC",
                            "Data source", "Measurement kind", "Resource name", "Resource ID", "Metric scope", "Coverage / next step"], quota_rows()),
                ("Scope coverage", scope_headers, (scope_row(r) for r in records("report_scopes"))),
                ("Errors and gaps", scope_headers, issues()),
                ("Discovered catalog", ["Subscription name", "Subscription ID", "Type", "Code", "Display name"], coverage_rows()),
            ])
