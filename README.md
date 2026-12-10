# Azure Quota Desk

A local web application for browsing accessible Azure subscriptions, reading regional quota limits and usage, and submitting reviewed batches of quota increase requests across subscriptions, providers, and regions.

**Independent utility, provided as is.** This is not an official Microsoft support tool. Results may be incomplete or stale; quota requests are not guaranteed approval or deployment capacity. Use only with authorization on a trusted, single-user machine. See [the full disclaimer](DISCLAIMER.md) before use.

## Documentation

- [Short Word quick-start guide with screenshots](docs/Azure-Quota-Desk-Quick-Start.docx)
- [Setup, sharing, troubleshooting, and operations](docs/OPERATIONS.md)
- [Disclaimer, limitations, and responsibility](DISCLAIMER.md)
- [Quota workflow](#workflow), [Excel reporting](#excel-reports-and-coverage), and [permissions and local data](#permissions-and-local-data)

## Run on Windows

Requires Python 3.11+ and [Azure CLI](https://aka.ms/installazurecliwindows). No Python or JavaScript packages are required.

The application runs independently of Copilot. Extract the source into a folder you own; `C:\quota` below is only an example. Your friend must sign in with their own Azure account.

```powershell
cd C:\quota
.\start.ps1
```

The launcher checks the Azure CLI quota extension, prompts for `az login` if needed, and opens **http://127.0.0.1:8765**. If script execution is restricted, run these commands directly:

```powershell
az login
az extension add --name quota
python app.py
```

Use `python app.py --port 8766 --no-browser` to choose another port or skip opening a browser. Stop with Ctrl+C. Do not expose this development application through a public proxy or port forwarding.

Private history and saved sets are stored outside the source folder in `%LOCALAPPDATA%\AzureQuotaDesk`. For a separate workspace use `python app.py --port 8766 --data-dir "$env:LOCALAPPDATA\AzureQuotaDesk-Second"`. Private database paths inside the source folder are rejected.

Run only one instance per data directory, even across separate source copies. A different port alone does not isolate history. Wait for quota submissions to finish before stopping or upgrading the app; closing its terminal may interrupt submissions. Reload browser tabs after a restart because the local session token changes.

## Share safely

Share reviewed source only. The [sharing instructions](docs/OPERATIONS.md#sharing-a-clean-source-package) include a file allowlist excluding private history, reports, credentials, and caches. Never copy `%LOCALAPPDATA%\AzureQuotaDesk` or your Azure CLI profile into a repository or ZIP. The Word guide uses synthetic demo data only.

This project does not currently include a distribution license. The code owner should confirm redistribution rights and select an appropriate license before publishing or broadly redistributing it. The disclaimer is not a license grant.

## Workflow

1. Connect with your Azure CLI session. **No subscription or region is preselected and no quota scan starts automatically.** Only enabled subscriptions can be selected. Authenticate to another tenant with `az login --tenant YOUR_TENANT_ID`, or refresh the CLI cache with `az account list --refresh`, then reconnect. The app does not change your CLI default subscription.
2. Search subscriptions by name/ID. A normal row click replaces the selection, Ctrl/Cmd toggles items, Shift selects a visible range, and Ctrl+A selects shown items. **Select shown** adds filtered matches; **Only matches** replaces the entire selection; **Clear all** removes even hidden selections. Counts and selected-item reviews expose anything hidden by search. Clicking the small checkbox square also toggles an individual item.
3. Selecting the first subscription loads its region/provider catalog; it does not fetch quotas. Search and select regions explicitly. Catalogs are cached for ten minutes; Reconnect refreshes the current catalog. Five quota-supported providers are selected by default. Familiar application services are also shown but not selected, with quota-API coverage caveats. Other namespaces require the advanced toggle.
4. Choose **Review & load quotas** or **Excel report for selection**. The preview lists exact subscription IDs, regions, providers, and scope count. Confirm to start a persisted, read-only job. Later selection edits never expand an already-started job. A quota-name filter is available under Report options.
5. Open **Jobs & progress** to view state, scope counts, rows, partial Excel, and **Cancel job**. **Live Azure command activity** shows the current phase, exact scope, elapsed time, queue state, errors, and per-command cancellation. **Stop all reads** stops fetching/catalog/job reads, not quota writes. Read commands time out after 60 seconds; one load/report job runs at a time.
6. Results are filtered and paginated server-side, 100 rows per page, so large reports do not render thousands of DOM rows. **View results** opens a saved job without another Azure scan. Scope errors show the latest 50 messages; Excel contains the full coverage history.
7. For increases, check eligible quota rows, enter **new total limits**, and add them to the separate batch. Review exact subscriptions, regions, providers, and amounts before confirming. Maximum 100 requests. The current Azure limit is rechecked before each sequential `az quota update --no-wait`. A changed limit fails before submission. Batches are not atomic.
8. **Submitted is not approved.** Check actual Azure approval status and local submission history. Network/CLI failures during a write are **Uncertain**; check Azure before retrying. No quota write is retried automatically. Stop all reads does not cancel writes or reverse requests received by Azure.

Microsoft.Quota limits and usage use `az quota list` and `az quota usage list`; PaaS readers supplement or fall back as described below. Unknown or unsupported values are never unlimited. The API does not cover every service; use [Azure My quotas](https://portal.azure.com/#view/Microsoft_Azure_Capacity/QuotaMenuBlade/~/myQuotas) or service-specific tooling for unsupported quotas, including Azure OpenAI quotas not exposed here. If authorized, register `Microsoft.Quota` for an explicitly selected subscription under Report options; registration is never automatic.

Requests may need manual review or be rejected by Azure. Quota does not guarantee available deployment capacity. Quota requests are free; deployed resources are billable.

## Saved selection sets and in-app help

Select subscriptions and regions, enter a **Set name**, and click **Save current set**. Choose a saved set and **Apply set** to replace those two selections. Providers and report options are unchanged; no quota scan starts. Sets survive browser and app restarts in the current user's private data directory, not the Azure account or source repository. Saving an existing name requires explicit replacement confirmation. **Delete set** does not change current choices or Azure resources.

Applying checks the current account's enabled subscriptions. If any saved subscriptions are unavailable, it leaves current choices unchanged. Region choices are checked against the first selected subscription's catalog; missing regions are reported rather than silently substituted. Review the exact scope before loading.

Click **Help** in the app for seven step-by-step scenarios: focused reads, saved sets, familiar services, Excel exports, progress/cancellation, quota increases, and Portal comparisons/history. The common-service picker includes SQL/Managed Instance/elastic pools, App Service/Functions, Storage/ADLS, Redis, Front Door, networking, Application Insights, Cosmos DB, Power BI Embedded, Synapse, Databricks, Event Grid, Service Bus, and Container Registry.

Service names do not guarantee complete quota coverage. The app tries `az quota` first, then uses read-only service-specific fallback readers for the common PaaS choices. Planning-sheet resource counts, tiers, and SKU sizes are not automatically quota resource names or adjustable limits.

## PaaS quota, usage, and inventory coverage

| Service | Service-specific reader and limitations |
| --- | --- |
| SQL Database / logical servers | Regional `Microsoft.Sql/locations/{region}/usages`, API `2025-01-01`, plus regional server counts |
| SQL Managed Instance | Show MI-specific metrics **only when returned**, plus regional instance counts. If no MI vCore metric is returned, show an explicit coverage gap. SQLDB/DW vCore limits are **not** MI limits; confirm MI quotas per hardware generation through Portal/support |
| Cosmos DB / MongoDB API accounts | Discover accounts in the selected primary/replica region and read account `/usages`, API `2025-04-15`. These are **account-wide**, not regional RU or subscription account quotas |
| Redis / Managed Redis | Regional `redis` and `redisEnterprise` resource counts. Quota limits remain **Unknown**, not a guessed published maximum |
| Container Registry | Regional registry counts plus `az acr show-usage` for per-registry usage/limits |
| App Service / Functions, Synapse, Databricks, Front Door, Application Insights, Event Grid, Service Bus, Power BI Embedded | Selected-region resource counts when quota data is unavailable; limits remain **Unknown** |
| MongoDB vCore clusters | Regional `mongoClusters` counts only; no cluster quota inferred |

SQL always supplements generic quota results with its regional usage reader. Other PaaS fallbacks run when Microsoft.Quota is unsupported or empty.

Rows and Excel identify **Data source**, **Measurement kind**, **Resource ID/name**, **Metric scope**, and **Coverage / next step**. Inventory and service-API rows are read-only and cannot enter increase batches. An inventory count is not quota usage, and an absent API limit is not unlimited. Microsoft.Quota rows retain fresh revalidation before a write.

SQL free-tier remaining allowances/countdowns are marked **Informational**, with no consumed-capacity percentage or high-usage alert. The returned `FreeLimitQuota` is subscription-wide, not regional; do not sum it across regions.

Detailed Cosmos/registry usage collection is capped at 25 resources per scope; excess resources are counted but the detail cap is explicitly reported as partial coverage. Cosmos account discovery may list accounts across the selected subscription to identify replicas, but reports include only accounts matching the selected region. Do not sum account-wide metrics across regions. Pagination is bounded and confined to the same ARM endpoint; all reads use the explicit subscription and existing cancellation/timeouts.

References: [SQL subscription usages](https://learn.microsoft.com/en-us/rest/api/sql/subscription-usages/list-by-location?view=rest-sql-2025-01-01), [SQL/MI quota requests](https://learn.microsoft.com/en-us/azure/azure-sql/database/quota-increase-request?view=azuresql), [Cosmos account usages](https://learn.microsoft.com/en-us/rest/api/cosmos-db-resource-provider/database-accounts/list-usages?view=rest-cosmos-db-resource-provider-2025-04-15), and [ACR usage](https://learn.microsoft.com/en-us/cli/azure/acr#az-acr-show-usage).

### Example: check SQL Managed Instance and export evidence

1. Select the required subscriptions and regions. Search providers for **SQL**, then click its row to select only `Microsoft.Sql`.
2. Choose **Review & load quotas**, verify the scope, and confirm. Follow **Jobs & progress** or **Activity**; cancel reads there if needed.
3. In results, search **ManagedInstance**. Inspect returned Standard, Premium, and Memory Optimized MI vCore quota metrics, where available. SQLDB/DW vCore limits do not establish MI capacity. A missing-MI coverage row means verify through Portal/support, not unlimited quota.
4. Read **Source**, **Measurement kind**, **Metric scope**, coverage notes, units, and collection time. Inventory counts and remaining free-tier allowances are not consumed quota; informational values do not trigger utilization alerts.
5. Download Excel from that same job; no second scan is needed. Inspect **Summary**, **Scope coverage**, and **Errors and gaps**. Service-specific rows are read-only even when a numeric limit is returned; request those changes through service Portal/support.

For Redis, Cosmos, or ACR, repeat with that provider instead. Redis fallback counts do not establish quota/headroom. Cosmos account-wide usage can repeat in reports for multiple replica regions; never sum it as regional usage. Older saved jobs retain their original data and are not backfilled by an upgrade: start a new scoped job to collect PaaS fields.

## Comparing with Azure Portal

Compare the same **subscription ID + provider + region code + data source + resource ID + metric name**, including the metric's regional/account/subscription scope. For example, Storage Accounts in East US and Southeast Asia have independent usage even when their limits are both 250. Rows show region display names/codes and subscription IDs to make this distinction explicit. A registration error for another subscription is not an error on the successful quota row.

API request eligibility does not verify your account's write permissions. A read-only Azure account can see quota rows but cannot necessarily request increases. Azure enforces those permissions on submission.

## Excel reports and coverage

Use **Excel report for selection** to collect an actual `.xlsx` workbook:

1. Select the subscriptions, regions, and providers in the shared workspace. The default report uses **exactly those selections**, not every region or every subscription.
2. Optional: use **Select shown** with no search filter to select all listed subscriptions/regions. Advanced report options separately opt into all regions or all provider namespaces discovered for each selected subscription. Neither is enabled by default.
3. Optionally filter quota resource names/descriptions, review the scope snapshot, and start the read-only job.
4. Download Excel from Jobs & progress at any time, including cancelled/interrupted partial results. A load job can also be downloaded directly; no need to run an identical report again.

Reports validate region/provider catalogs **individually for each selected subscription**. Explicit lists are never expanded. Known PaaS adapters can attempt their service endpoints even when provider discovery omits the namespace; errors remain coverage gaps. All-region mode includes logical/global regions advertised by Azure. Region metadata uses `az rest`; quota values use `az quota` first, with the read-only PaaS fallbacks described above. Each command targets its explicit subscription and authentication context.

Exhaustive options can still involve millions of combinations and take hours or days; focused selection is the primary way to avoid that cost. A job uses at most two scope workers; the app allows at most four concurrent CLI commands including metadata/status work. Commands are visible and cancellable. The exact planned count is shown for explicit lists; discovery-mode totals grow as catalogs are found. Missing Microsoft.Quota registration blocks remaining quota-only scopes instead of repeating calls; independent PaaS fallbacks can still run. Reads never register providers or submit increases.

Workbooks contain **Summary**, **Subscriptions**, **Quotas**, **Scope coverage**, **Errors and gaps**, and **Discovered catalog** sheets. Quotas include subscription and tenant IDs, region names/codes, usage, limits, available quota, utilization percentage, and UTC collection times. Filters and frozen headers are included. Large sheets split at Excel's row limit. Numeric blanks mean unknown/not returned, not zero or unlimited. Exported names and errors are stored as text, never formulas.

No Azure interface exposes every service quota through Microsoft.Quota. Unsupported providers, empty responses, access failures, disabled subscriptions, and missing registration are explicitly reported as gaps. An interrupted or cancelled report is partial, not complete. Collection spans time rather than producing an atomic Azure snapshot.

Report progress and results persist locally in the same database as request history. Reports continue if the browser closes, but not if the application stops. Interrupted reports remain downloadable and are never restarted automatically; start a new report when needed.

The Activity view is an in-memory log of the latest 80 commands for the current app process; it resets on restart. Job data, scope outcomes, and quota rows remain in SQLite. Cancelling a job stops its queued work and asks the running CLI read processes to exit. There can be a short cleanup delay. Quota writes are deliberately excluded from read cancellation.

## Permissions and local data

- Reader or equivalent for subscription, provider, quota, and usage reads.
- Quota Request Operator or equivalent for increases.
- Provider registration permissions for the optional registration action.
- Credentials remain in the Azure CLI credential store; the app never reads or sends access tokens to the browser.
- Local batch history, saved selection sets, and reports are saved in `%LOCALAPPDATA%\AzureQuotaDesk\requests.sqlite3`, outside the source repository. Treat this folder as private account metadata. Stop the app before moving, backing up, or removing its database and SQLite `-wal`/`-shm` sidecars. Do not copy private data into the repository.
- Only loopback is bound. API requests require a per-launch session token; host/origin checks reject cross-origin requests. These controls are not user authentication: another local user or process able to reach the port can obtain the page and its token and potentially act using the Azure CLI permissions of the app process. Do not use this tool on an untrusted or shared machine or expose it through a proxy, tunnel, remote desktop sharing arrangement, or port forwarding.
- The application has no added analytics service. Azure CLI, Microsoft sign-in, and Azure services may have their own telemetry, logging, and retention policies. Downloaded Excel files are additional copies of account metadata; protect them and follow your organization's policies.

See the [operations guide](docs/OPERATIONS.md) for credential handling, shutdown, data retention, troubleshooting, and action-by-action Azure effects.

## Tests

```powershell
python -m unittest discover -s tests -v
node --check static\app.js
node --test tests\selection.test.mjs
```

Tests use a mocked Azure CLI and never submit real quota changes.
The suite also exercises the complete browser flow when Chrome/Edge and Node.js 22+ are installed; otherwise that test is skipped.
