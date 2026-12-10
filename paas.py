import re
import threading
from urllib.parse import quote, unquote, urlparse

from activity import current_context


SERVICES = {
    "Microsoft.Sql": ("servers", "managedInstances"),
    "Microsoft.Web": ("serverfarms", "sites"),
    "Microsoft.Cache": ("redis", "redisEnterprise"),
    "Microsoft.DocumentDB": ("databaseAccounts", "mongoClusters"),
    "Microsoft.ContainerRegistry": ("registries",),
    "Microsoft.Cdn": ("profiles",),
    "Microsoft.Insights": ("components",),
    "Microsoft.PowerBIDedicated": ("capacities",),
    "Microsoft.Synapse": ("workspaces",),
    "Microsoft.Databricks": ("workspaces",),
    "Microsoft.EventGrid": ("topics", "domains", "namespaces"),
    "Microsoft.ServiceBus": ("namespaces",),
}
SQL_HELP = "https://learn.microsoft.com/en-us/azure/azure-sql/database/quota-increase-request?view=azuresql"


class PaasReaders:
    def __init__(self, owner, error, cancelled, numeric, collection):
        self.owner, self.error, self.cancelled = owner, error, cancelled
        self.numeric, self.collection = numeric, collection
        self.lock = threading.Lock()
        self.job = None
        self.probe_errors = {}

    def probe_error(self, data, error=None):
        job = current_context()["job_id"]
        if not job:
            return None
        with self.lock:
            if self.job != job:
                self.job, self.probe_errors = job, {}
            key = (data["subscription"], data["provider"])
            if error is not None and any(word in str(error).lower() for word in
                                          ("badrequest", "not supported", "unsupported", "missingregistration")):
                self.probe_errors[key] = error
            return self.probe_errors.get(key)

    def check_cancelled(self):
        event = current_context()["cancel"]
        if event and event.is_set():
            raise self.cancelled("PaaS read cancelled by the user.")

    def rest_list(self, path, version, data):
        initial = f"https://management.azure.com{quote(path, safe='/')}?api-version={version}"
        url, seen, rows = initial, set(), []
        expected = urlparse(initial)
        while url:
            self.check_cancelled()
            if not isinstance(url, str):
                raise self.error("Invalid service-API pagination link.")
            parsed = urlparse(url)
            if (parsed.scheme != "https" or parsed.netloc.lower() != "management.azure.com" or
                    parsed.fragment or unquote(parsed.path).lower() != unquote(expected.path).lower() or
                    url in seen or len(seen) >= 100):
                raise self.error("Invalid or excessive service-API pagination; partial data was not treated as complete.")
            seen.add(url)
            response = self.owner.cli("rest", "--method", "get", "--subscription", data["subscription"], "--url", url)
            rows.extend(self.collection(response))
            url = response.get("nextLink") if isinstance(response, dict) else None
        return rows

    def row(self, data, name, label, usage=None, limit=None, **extra):
        usage, limit = self.numeric(usage), self.numeric(limit)
        return {**data, "name": name, "label": label, "usage": usage, "limit": limit,
                "available": max(0, limit - usage) if usage is not None and limit is not None else None,
                "unit": "Count", "requestable": False, "resourceType": None,
                "source": "ARM resource inventory", "measurementKind": "Inventory",
                "metricScope": "Regional", "resourceId": "", "resourceName": "", **extra}

    def usage_rows(self, metrics, data, source, resource=None):
        rows = []
        for item in metrics:
            if not isinstance(item, dict):
                raise self.error("Service usage returned an invalid metric record.")
            prop = item.get("properties") or item
            if not isinstance(prop, dict):
                raise self.error("Service usage returned invalid metric properties.")
            name = prop.get("name") or item.get("name")
            label = prop.get("displayName")
            if isinstance(name, dict):
                label = label or name.get("localizedValue")
                name = name.get("value")
            if not isinstance(name, str) or not name:
                continue
            limit = self.numeric(prop.get("limit"))
            message = "Read-only service usage/limit; use the service Portal or support for changes."
            if limit == 0 and data["provider"] != "Microsoft.Sql":
                limit = None
                message += " API limit 0 is ambiguous here; treated as unknown, not unlimited."
            informational = data["provider"] == "Microsoft.Sql" and name.lower().endswith(
                ("daysleft", "tokensleft", "monthsleft"))
            if informational:
                message = "Informational remaining allowance/countdown, not consumed quota; excluded from utilization alerts."
            rows.append(self.row(
                data, name, label or name, prop.get("currentValue"), limit,
                source=source, measurementKind="Informational" if informational else "Service usage/limit",
                utilizationApplicable=not informational, unit=prop.get("unit") or "Count",
                resourceId=(resource or {}).get("id", ""), resourceName=(resource or {}).get("name", ""),
                metricScope="Account-wide (not regional)" if data["provider"] == "Microsoft.DocumentDB" else
                "Subscription-wide (not regional)" if data["provider"] == "Microsoft.Sql" and name == "FreeLimitQuota" else
                "Resource" if resource else "Regional", message=message,
                **({"available": None} if informational else {}),
            ))
        return rows

    def inventory(self, data, resource_type):
        resources = self.collection(self.owner.cli(
            "resource", "list", "--subscription", data["subscription"], "--resource-type",
            f"{data['provider']}/{resource_type}", "--location", data["region"],
        ))
        if any(not isinstance(r, dict) or not isinstance(r.get("type"), str) or
               not isinstance(r.get("location"), str) or not r["type"] or not r["location"] or
               not isinstance(r.get("id"), str) or not r["id"].lower().startswith(
                   f"/subscriptions/{data['subscription']}/".lower()) for r in resources):
            raise self.error("Resource inventory returned incomplete records; no zero count was assumed.")
        region = re.sub(r"\s+", "", data["region"]).lower()
        return [r for r in resources if
                re.sub(r"\s+", "", r.get("location", "")).lower() == region and
                r.get("type", "").lower() == f"{data['provider']}/{resource_type}".lower()]

    def read(self, data, original_error=None):
        rows, warnings = [], []
        if original_error:
            warnings.append(f"Microsoft.Quota unavailable; using read-only PaaS fallback. {original_error}")
        warnings.append("Service-specific results are not automatically adjustable. Inventory counts are not quota limits.")
        provider, subscription, region = data["provider"], data["subscription"], data["region"]
        if provider == "Microsoft.Sql":
            try:
                metrics = self.rest_list(
                    f"/subscriptions/{subscription}/providers/Microsoft.Sql/locations/{region}/usages",
                    "2025-01-01", data,
                )
                rows.extend(self.usage_rows(metrics, data, "Microsoft.Sql subscription usages API (2025-01-01)"))
                if not any("managedinstance" in re.sub(r"\s+", "", r["name"] + r["label"]).lower() and
                           "core" in (r["name"] + r["label"]).lower() and
                           "quota" in (r["name"] + r["label"]).lower() for r in rows):
                    rows.append(self.row(
                        data, "managedInstanceQuotaCoverage", "SQL MI vCore quota coverage",
                        source="Microsoft.Sql subscription usages API (2025-01-01)",
                        measurementKind="Coverage gap", message="No MI-specific quota metric returned. SQLDB/DW vCore quota is NOT SQL MI quota. Verify MI limits per hardware generation in Portal/support. " + SQL_HELP,
                    ))
                warnings.append("SQL MI quotas are per hardware generation. Only returned MI-specific metrics apply; SQLDB/DW limits must not be used as MI limits.")
            except self.error as error:
                warnings.append(f"SQL regional usage API failed: {error}")
        if provider == "Microsoft.DocumentDB":
            self.read_cosmos(data, rows, warnings)
        else:
            for resource_type in SERVICES[provider]:
                self.check_cancelled()
                try:
                    resources = self.inventory(data, resource_type)
                    rows.append(self.row(
                        data, f"inventory-{resource_type}", f"{resource_type} (resource count, not quota)", len(resources),
                        message="Selected-region resource count only. No subscription/SKU quota limit is inferred.",
                    ))
                    if provider == "Microsoft.ContainerRegistry":
                        for resource in resources[:25]:
                            self.check_cancelled()
                            try:
                                name = resource.get("name", "")
                                if not re.fullmatch(r"[a-zA-Z0-9]+", name):
                                    raise self.error("Invalid registry name returned.")
                                metrics = self.collection(self.owner.cli(
                                    "acr", "show-usage", "--name", name, "--subscription", subscription,
                                ))
                                rows.extend(self.usage_rows(metrics, data, "Azure Container Registry show-usage", resource))
                            except self.error as error:
                                warnings.append(f"Registry usage failed: {error}")
                        if len(resources) > 25:
                            warnings.append("Only the first 25 registries had usage read; coverage is partial.")
                except self.error as error:
                    warnings.append(f"{resource_type} inventory failed: {error}")
        if not rows:
            rows.append(self.row(
                data, "serviceQuotaCoverage", "Service quota coverage unavailable",
                measurementKind="Coverage gap", source="Service-specific fallback",
                message="No reliable quota or usage was returned. Use Azure Portal/service-specific support; this is not unlimited quota.",
            ))
        return {"rows": rows, "warning": "\n".join(warnings)}

    def read_cosmos(self, data, rows, warnings):
        try:
            accounts = self.collection(self.owner.cli("cosmosdb", "list", "--subscription", data["subscription"]))
            region = data["region"].lower()
            selected = []
            expected = rf"/subscriptions/{re.escape(data['subscription'])}/resourceGroups/[^/]+/providers/Microsoft\.DocumentDB/databaseAccounts/[^/]+"
            for account in accounts:
                if (not isinstance(account, dict) or not isinstance(account.get("id"), str) or
                        not re.fullmatch(expected, account["id"], re.I) or any(c in account["id"] for c in "\\\r\n")):
                    raise self.error("Cosmos account discovery returned an incomplete or cross-subscription record.")
                properties = account.get("properties") or account
                if not isinstance(properties, dict):
                    raise self.error("Cosmos account discovery returned invalid properties.")
                if any(not isinstance(properties.get(key, []), (list, type(None)))
                       for key in ("locations", "readLocations", "writeLocations")):
                    raise self.error("Cosmos account discovery returned invalid region metadata.")
                locations = (properties.get("locations") or []) + (properties.get("readLocations") or []) + (properties.get("writeLocations") or [])
                if any(not isinstance(l, dict) or not isinstance(l.get("locationName"), str) for l in locations):
                    raise self.error("Cosmos account discovery returned invalid replica metadata.")
                locations = [l.get("locationName", "") for l in locations] + [account.get("location", "")]
                if any(not isinstance(location, str) for location in locations) or not any(locations):
                    raise self.error("Cosmos account discovery returned no reliable region metadata; no zero count was assumed.")
                if region in [re.sub(r"\s+", "", location).lower() for location in locations]:
                    selected.append(account)
            rows.append(self.row(
                data, "inventory-databaseAccounts", "Cosmos accounts in selected region (resource count, not quota)",
                len(selected), message="Includes listed replica regions. Account usage below is account-wide, not regional; do not sum it across regions.",
            ))
            for account in selected[:25]:
                self.check_cancelled()
                try:
                    resource_id = account.get("id", "")
                    if not re.fullmatch(expected, resource_id, re.I) or any(c in resource_id for c in "\\\r\n"):
                        raise self.error("Cosmos account ID does not match the selected subscription/provider.")
                    metrics = self.rest_list(resource_id + "/usages", "2025-04-15", data)
                    rows.extend(self.usage_rows(metrics, data, "Cosmos DB account usages API (2025-04-15)", account))
                except self.error as error:
                    warnings.append(f"Cosmos account usage failed: {error}")
            if len(selected) > 25:
                warnings.append("Only the first 25 Cosmos accounts had usage read; coverage is partial.")
            warnings.append("Cosmos account usage does not establish a subscription-wide account or regional RU quota. MongoDB vCore clusters are not databaseAccounts; their limits are not inferred.")
        except self.error as error:
            warnings.append(f"Cosmos account discovery failed: {error}")
        self.check_cancelled()
        try:
            clusters = self.inventory(data, "mongoClusters")
            rows.append(self.row(data, "inventory-mongoClusters", "MongoDB vCore clusters (resource count, not quota)",
                                 len(clusters), message="Regional resource count only; no MongoDB vCore cluster quota was returned."))
        except self.error as error:
            warnings.append(f"MongoDB vCore inventory failed: {error}")
