# Setup, sharing, troubleshooting, and operations

Read [DISCLAIMER.md](../DISCLAIMER.md) before using or distributing the application. This guide describes the existing application; it does not grant Azure permissions or replace your organization's policies.

## Requirements

| Requirement | Purpose |
| --- | --- |
| A trusted Windows computer and local browser | Supported launcher workflow; not a shared or publicly hosted service |
| Python 3.11 or newer | Runs the server, SQLite history, and Excel generation |
| Azure CLI available as `az` | Microsoft sign-in and Azure management operations |
| Azure CLI `quota` extension | Quota discovery, usage, submissions, and status |
| Network access to Microsoft authentication and Azure management endpoints | Required for live Azure operations |
| Appropriate Azure role assignments | Read quotas, request increases, or optionally register a provider |

No Copilot subscription, app registration, client secret, API key, Python packages, or JavaScript packages are required to run this application. Node.js is optional and used only for development checks/browser tests.

The friend receiving the source must use their own authorized Azure sign-in. Do not send an authenticated copy of your working environment.

## First run

Install [Python](https://www.python.org/downloads/windows/) and [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli-windows). Ensure both commands are available in a newly opened terminal:

```powershell
python --version
az version
```

Extract the source into a folder you own, open PowerShell there, and run:

```powershell
.\start.ps1
```

The launcher checks the quota extension and installs it if missing. It checks the current CLI account and starts interactive Microsoft sign-in if needed. The browser then opens `http://127.0.0.1:8765`.

If PowerShell script execution is restricted, do not weaken an organization-managed execution policy. Use the equivalent commands:

```powershell
az login
az extension add --name quota
python app.py
```

If already authenticated, you can start directly with `python app.py`; the quota extension must already be installed.

Use a different port if another program occupies the default:

```powershell
python app.py --port 8766 --no-browser
```

Open the printed URL manually. Run only one instance against the same private data directory, even from different source copies or ports. Keep the terminal/application process running while using the dashboard.

Private history defaults to `%LOCALAPPDATA%\AzureQuotaDesk`, outside the source repository. An independent workspace can be specified with `python app.py --port 8766 --data-dir "$env:LOCALAPPDATA\AzureQuotaDesk-Second"`. Private database paths inside the source folder are rejected.

## Sign-in, tenants, and permissions

The application uses the Azure CLI session of the operating-system account that launched it. Its account context is independent of whichever account is signed into Azure Portal in your browser.

Inspect the current default account locally:

```powershell
az account show
```

Do not paste this output publicly without redacting account metadata. To sign into a particular tenant or refresh subscription discovery:

```powershell
az login --tenant YOUR_TENANT_ID
az account list --refresh --output none
```

Click **Reconnect** afterward. The app lists subscriptions returned by the CLI cache; it cannot enumerate tenants you have not authenticated to or subscriptions your account cannot access. Tenant policy and additional authentication challenges may prevent reads even when an entry appears in the cache.

| Operation | Typical required access |
| --- | --- |
| Read subscription/provider metadata, quota limits, and usage | Reader or equivalent permissions for those operations |
| Submit an increase | Quota Request Operator or equivalent permissions, subject to service-specific requirements |
| Register `Microsoft.Quota` | Permission to register resource providers on the target subscription |

Actual Azure authorization and service rules are authoritative. API request eligibility is not a permission check. Ask your Azure administrator for least-privilege access; do not grant Owner simply to make the app work.

Each quota command explicitly specifies its subscription so the matching tenant/account context can be used. The application does not call `az account set` or intentionally change your default subscription.

## Actions and side effects

| Action | Azure effect | Local effect |
| --- | --- | --- |
| Run launcher | May install a CLI extension and initiate sign-in | Azure CLI manages its configuration/credentials; app initializes local SQLite data |
| Connect | Reads the CLI subscription list; no default subscription or region is selected | Browser displays the picker |
| Choose a subscription | Reads its region/provider catalog, cached for ten minutes | Updates available choices, not quota results |
| Confirm a quota load | Read-only quota, service usage, or resource discovery for the reviewed subscriptions/regions; Cosmos discovery lists subscription accounts to identify replicas | Persists a tracked load job and paginated results |
| Generate report | Read-only Azure queries | Stores progress/results in SQLite |
| Download Excel | No new Azure request is required by export itself | Browser saves an account-metadata workbook to its download location |
| Check Azure request status | Reads Azure request status | Updates the browser display |
| Register quota provider | Explicit provider-registration change on the selected subscription | Displays the CLI result |
| Confirm request batch | Submits quota increase requests | Persists per-item submission outcomes |
| Cancel load/report job | Stops queued work and cancels in-flight CLI reads | Retains partial results and coverage messages |
| Stop all reads / Cancel read | Cancels metadata/status/fetch reads and associated jobs, not quota writes | Updates live command/job states |

Browsing and reporting do not automatically register providers or submit quota increases. Resource deployment is not implemented.

## Safe quota workflow

Start with one subscription, one region, and one provider. No subscription or region is automatically selected. No quota scan begins when connecting or searching.

All three pickers support name/ID search, normal click to replace the entire selection, Ctrl/Cmd+click to toggle, Shift+click for a visible range, and Ctrl+A while the list is focused to select shown items. Arrow keys move the active row; Space toggles it. Clicking a checkbox square toggles without requiring Ctrl. Disabled subscriptions cannot be selected.

**Select shown** adds visible matches. **Only matches** clears the prior selection, including hidden items, then selects the current matches. **Clear all** also removes hidden items. Search itself does not deselect anything: the count explicitly says when selected items are hidden, and Review selected items lists their names and IDs. A full name phrase must match; words and digits are not combined from unrelated parts of an ID.

The region catalog is loaded for the first explicitly selected subscription. Other selected subscriptions are validated individually when the job runs. Catalogs are cached for ten minutes; Reconnect refreshes the current catalog. Regions are never automatically selected. Five quota-supported providers are selected initially. Familiar application services are visible but unselected and display coverage caveats. Show all namespaces is an advanced opt-in because many namespaces do not support Microsoft.Quota.

Before each load or report, review the exact subscription IDs, region codes, providers, and scope count in the confirmation dialog. That snapshot is immutable for the running job; editing the workspace affects only the next job.

When comparing with Azure Portal, match **subscription ID + provider + region code + data source + resource ID + metric name**, and inspect the metric's scope and units. For example, East US and Southeast Asia have independent storage-account usage, but an account-wide metric can repeat across replica regions. A successful row for one subscription does not cancel out a registration error for another.

If a selected subscription needs `Microsoft.Quota` registration, obtain authorization before using the explicit registration action. Registration can take several minutes and can fail under your organization's policy. Retry the scan only after it completes.

For increases, enter the **new total limit**, not an amount to add. For example, to increase a limit of 100 to 150, enter 150, not 50. Add items to the batch and review every subscription ID, provider, region, resource, and amount before confirmation.

The app rechecks the current limit before submitting. If it changed after review, refresh and prepare a new request. The batch limit is 100 requests, submissions are sequential, and batches are not atomic.

| Local item state | Meaning and response |
| --- | --- |
| Queued | Waiting for submission; leave the app running |
| Submitting | Validation/submission is in progress; do not restart the app |
| Submitted | CLI accepted the submission command; this is not Azure approval |
| Failed | Pre-submission validation/read failed; inspect the reason before preparing a new request |
| Uncertain | A submission may have reached Azure or the app stopped mid-flight; check Azure before retrying |

Use **Azure approval status** to retrieve actual request states for the relevant scope. No automatic retry of quota writes is performed. Stopping the application while a command is in flight does not guarantee that Azure stopped processing it.

## Saved subscription and region sets

Choose the required subscriptions and regions, enter a name under **Saved subscription & region sets**, and click **Save current set**. The saved data contains that name, subscription IDs, region codes, and update time. It does not contain credentials, provider choices, report options, or quota increase values. Sets persist in the same local SQLite database as history.

Choose a saved set and **Apply set**. This replaces both selections, clears their search filters, and checks the selected subscription's region metadata. It never starts a quota scan. Provider selections and report options remain unchanged. The saved scope still requires explicit review before loading or reporting.

If a saved subscription is no longer enabled/accessible in the current CLI session, the set is not applied and current choices stay unchanged. Reconnect to the correct account/tenant. Region choices unavailable in the first selected subscription's catalog are reported and not substituted. The usual per-subscription validation still applies when starting a job.

Saving the same name requires replacement confirmation. Set names differing only in ASCII letter case refer to the same set. Delete set removes the shortcut only; it does not alter current choices, stored reports, or Azure resources. To make a copy, enter another name. There is no automatic saved-set selection on startup.

## In-app help and familiar service names

Use **Help** in the top navigation to open step-by-step scenarios without leaving the app. It covers small checks, saved selections, provider coverage, selected/broad exports, stopping reads, safe increase requests, and Portal/history comparisons.

The default provider picker has friendly service names and search aliases:

| Familiar service | Namespace |
| --- | --- |
| Virtual machines / VM-family vCPUs | `Microsoft.Compute` |
| VNet, Application Gateway / AAG / WAF, network quotas | `Microsoft.Network` |
| Container Apps | `Microsoft.App` |
| Storage accounts / ADLS Gen2 | `Microsoft.Storage` |
| Machine Learning | `Microsoft.MachineLearningServices` |
| SQL Database, logical servers, elastic pools, Managed Instance | `Microsoft.Sql` |
| App Service plans, Web Apps, Functions | `Microsoft.Web` |
| Redis / Azure Cache | `Microsoft.Cache` |
| Modern Front Door / CDN | `Microsoft.Cdn` |
| Application Insights | `Microsoft.Insights` |
| Cosmos DB / MongoDB | `Microsoft.DocumentDB` |
| Power BI Embedded | `Microsoft.PowerBIDedicated` |
| Synapse workspaces | `Microsoft.Synapse` |
| Databricks | `Microsoft.Databricks` |
| Event Grid | `Microsoft.EventGrid` |
| Service Bus | `Microsoft.ServiceBus` |
| Azure Container Registry / ACR | `Microsoft.ContainerRegistry` |

Only the first five are initially selected. **Reset to quota-supported defaults** returns to those five. Additional common services use read-only PaaS fallbacks if `az quota` is unsupported or empty. SQL always supplements generic quota data with regional service usage. Failures remain coverage gaps, not unlimited quota.

SQL uses the regional subscription-usage endpoint with API version `2025-01-01`, preserving returned metric names/labels. SQLDB/DW regional vCores are not SQL MI vCores. Missing MI-specific vCore metrics create a visible gap; verify MI quotas per hardware generation in Portal/support. Redis/Managed Redis return selected-region resource counts only when the quota API cannot report limits.

For an MI check, select the intended subscriptions/regions and only **SQL / Managed Instance**, review and load, then search results for **ManagedInstance**. Inspect returned Standard, Premium, and Memory Optimized vCore quota rows where available. Download Excel from the same job. A numeric service-API limit does not enable an in-app increase; use service Portal/support.

SQL countdowns and remaining free allowances are marked **Informational**, not consumed quota. They have no available-capacity calculation or utilization percentage and do not enter high-usage alerts. `FreeLimitQuota` is subscription-wide, not regional; do not sum it across regions.

Cosmos DB uses account usage API `2025-04-15` after discovering accounts in the selected primary/replica region. The metric scope is explicitly account-wide, not regional, and must not be summed across regions. MongoDB vCore cluster counts are separate. ACR uses per-registry `az acr show-usage`. Other listed PaaS services currently provide region-filtered resource counts, not inferred limits.

Every fallback row is read-only. Source, measurement kind, resource identity, metric scope and coverage notes appear in the table and Excel. Unknown, negative, nonnumeric or ambiguous limits are not unlimited. A non-SQL service usage limit of zero is conservatively shown as Unknown; SQL's explicitly returned zero boundary is retained. At most 25 Cosmos accounts/registries get detailed usage per scope, with a partial-coverage warning when capped. Inventory counts still cover all returned matching resources. Resource discovery/usage honors cancellation and existing CLI timeouts.

References and exact coverage are in [PaaS coverage](../README.md#paas-quota-usage-and-inventory-coverage). Common-provider selection does not promise full SKU or subscription quota support.

Inventory fallbacks cover the listed resource types, not a complete deployed-resource inventory or SKU-sizing calculator. App Service/Function app instance counts, SQL tiers/pools, Redis sizes, workspace counts, and similar planning-sheet values do not automatically correspond to adjustable quota resource names. Databricks may also depend on Compute VM-family quotas.

## Jobs, progress, and stopping work

**Load quotas and Excel reporting are both persisted background jobs.** Open **Jobs & progress** from the top navigation to see job type/status, completed/planned scope checks, collected rows, coverage messages, current scope, View results, Excel download, and Cancel job. One load/report job can run at a time; stop or finish it before starting another.

**Live Azure command activity** shows running and queued commands, phase, subscription/scope, elapsed time, a 60-second read timeout, and the most recent 80 outcomes/errors. This command log resets on application restart. Job records and results persist.

**Cancel job** signals cancellation to its running CLI processes and stops scheduling new reads. **Cancel read** stops a standalone metadata/status command; if it belongs to a job, its owning job is cancelled. **Stop all reads** cancels all those read operations and any active load/report job. There may be a short process-cleanup delay.

These controls **do not cancel quota increase submissions, undo provider registration, or reverse requests already received by Azure**. Writes have a separate 180-second command timeout and require checking Azure status after an uncertain outcome. Read cancellation is not a replacement for stopping a write in Azure.

Closing the browser does not stop a job. Returning to the dashboard shows it in Jobs & progress. Stopping the application interrupts the job; on restart it is marked Interrupted and is not resumed automatically. Partial data remains downloadable.

Results use server-side filtering and 100-row pages. View results on a saved job does not query Azure again. The table shows the job's frozen scope, not your current picker selection; this prevents old results being mistaken for a newly edited scope. Latest 50 coverage messages are shown in the UI; the workbook contains the complete history.

## Excel reporting

The report defaults to the explicit subscriptions, regions, and providers selected in the workspace. It does not silently add your default subscription or expand to every region. An unavailable region/provider combination is reported without substituting another scope.

For a fast initial test, choose one subscription, one region, and Storage or Compute. The initial common-provider selection includes Compute, Network, Container Apps, Storage, and Machine Learning; a normal provider-row click narrows that to one. Report options include an optional quota-name substring filter. That filter reduces returned rows, not which providers need to be queried.

Use Select shown with no filter to choose all listed subscriptions/regions if intended. Separate advanced report checkboxes opt into every region or every provider namespace discovered per selected subscription; both are off by default. Logical/global regions may be included in discovery mode. Disabled subscriptions are recorded but not queried.

Review the scope count before starting. Explicit lists have a fixed planned count; discovery-mode counts grow as catalogs are discovered. Exhaustive mode can involve millions of combinations, take hours or days, and encounter throttling. Unsupported scopes are reported. Missing Microsoft.Quota registration blocks remaining quota-only scopes; an aggregate blocker records the affected count, while independent PaaS fallbacks can continue.

At most two scope workers run for a job, and at most four CLI commands run concurrently across the app. Downloading during collection produces a partial workbook. A load job already has an Excel download; do not launch a duplicate report just to export loaded results.

| Workbook sheet | Contents |
| --- | --- |
| Summary | Job status, settings, counts, timing, and interpretation/coverage notes |
| Subscriptions | Subscription/tenant IDs, Azure state, scan state, and catalog counts |
| Quotas | Usage, limit, available quota, percentage where meaningful, eligibility, collection time, source, measurement kind, resource identity, metric scope, and coverage notes |
| Scope coverage | Read outcomes, errors/warnings, and aggregate blocked-scope counts |
| Errors and gaps | Unsupported, failed, empty, skipped, blocked, or incomplete coverage |
| Discovered catalog | Region and provider catalogs used for each discovered subscription |

Large sheets split at Excel's row limit. Numeric blanks mean unknown/not returned, not zero or unlimited. Text is exported as text rather than formulas. A report spanning hours or days is not an atomic Azure snapshot; use the per-row UTC collection time.

| Report state | Meaning |
| --- | --- |
| Queued / Running | Discovery or reads are ongoing; totals may still increase |
| Cancelling | No further work is intended after in-flight reads complete |
| Completed | The configured scan finished without recorded scope messages; this is still not a guarantee of every Azure service's coverage |
| Completed with gaps | Inspect Errors and gaps and Scope coverage before relying on results |
| Cancelled / Interrupted | Partial results only; unscanned scopes are not zero or unlimited |
| Failed | Discovery or a job-level operation failed; inspect the message and any partial workbook |

Reports are saved locally and survive restarts, but interrupted collection is not automatically resumed. Old reports are not backfilled with newly added PaaS readers or fields. Start a new scoped load/report if you need fresh service usage; View results only opens historical data.

## Privacy, storage, and cleanup

The code does not require an embedded tenant ID, subscription ID, password, client secret, or API key. Microsoft sign-in and Azure CLI manage credentials outside the application. Never copy or include the CLI profile/credential store in a shared package.

The server stores batch history, saved selection sets, and reports in `%LOCALAPPDATA%\AzureQuotaDesk\requests.sqlite3`, outside the application source and Git repository. SQLite may create `requests.sqlite3-wal` and `requests.sqlite3-shm` sidecars beside it. Account metadata can also appear in browser views, downloaded workbooks, screenshots, and CLI error messages. These local files are not encrypted by the application.

Apply your organization's access controls, disk-encryption, retention, backup, and sharing requirements. The application does not implement automatic data expiry. Deleting a workbook does not delete its source report from SQLite, and deleting SQLite does not delete already downloaded workbooks.

To remove local history, first wait for submissions to finish, stop every app instance using that database, and decide whether an approved backup is needed. Remove only `requests.sqlite3`, `requests.sqlite3-wal`, and `requests.sqlite3-shm` inside the explicitly selected private data directory, if present. This removes all local batches, saved selection sets, and reports; it does not cancel Azure requests or undo provider registration. The app recreates an empty database next time. Never copy this private directory into a repository.

For an older installation that used `.data` inside the source folder, stop all app instances before moving that entire directory (including SQLite sidecars) to an external private location. Do not overwrite an existing data directory. Start with `--data-dir` pointing to the moved directory if it is not the default location. Review source files before the first Git commit; deleting a committed secret later does not remove it from history.

Stopping or removing the application does not sign out Azure CLI. `az logout` affects your CLI session and other workflows using it; use it only intentionally.

Only run on a trusted, single-user machine. Any local user/process able to reach the loopback port may be able to operate it with the CLI privileges of the application process. Do not publish, tunnel, port-forward, or share the running app.

## Sharing a clean source package

Before sharing, confirm that you own or have permission to redistribute the source and that organizational policies permit it. No software distribution license has been selected; [DISCLAIMER.md](../DISCLAIMER.md) is not a license grant. Choose an appropriate license before public or broad distribution.

From the source folder, build a separate staging folder from an explicit file allowlist. This preserves the required folder structure without including SQLite data or generated caches:

```powershell
$source = (Get-Location).Path
$stage = Join-Path $env:TEMP ("AzureQuotaDesk-source-" + [guid]::NewGuid().ToString('N'))
$files = @(
    'app.py', 'activity.py', 'paas.py', 'reporting.py', 'excel.py', 'start.ps1',
    'README.md', 'DISCLAIMER.md', '.gitignore',
    'static\index.html', 'static\app.js', 'static\selection.js', 'static\styles.css',
    'docs\OPERATIONS.md',
    'docs\Azure-Quota-Desk-Quick-Start.docx',
    'tests\test_app.py', 'tests\test_browser.py',
    'tests\test_reporting.py', 'tests\test_activity.py', 'tests\test_paas.py',
    'tests\browser_smoke.mjs', 'tests\selection.test.mjs'
)
foreach ($file in $files) {
    $target = Join-Path $stage $file
    New-Item -ItemType Directory -Path (Split-Path $target) -Force | Out-Null
    Copy-Item -LiteralPath (Join-Path $source $file) -Destination $target
}
$zip = "$stage.zip"
Compress-Archive -Path (Join-Path $stage '*') -DestinationPath $zip
Write-Output "Review before sharing: $zip"
```

Inspect the ZIP before sending it. The included Word guide uses synthetic demo subscriptions and screenshots, not your account. The wildcard above applies only to the new, allowlisted staging folder, never your working folder. `.gitignore` does not filter `Compress-Archive` or manual copying. Do not add `%LOCALAPPDATA%\AzureQuotaDesk`, legacy `.data`, downloaded reports, private screenshots, credentials, local logs, generated caches, or copied Azure CLI configuration. The staging folder contains an extra source-only copy; remove it manually when no longer needed. Windows archive tools may omit hidden files such as `.gitignore`; the app does not require that file to run.

Your friend should extract to a new folder, install the prerequisites, run `.\start.ps1`, and sign in with their own account. Neither your local database nor your Azure credentials are needed. Do not redistribute third-party components bundled with your local Python or Azure CLI installation; the recipient should install those independently.

## Troubleshooting

| Symptom | Action |
| --- | --- |
| `python` or `az` not found | Install the prerequisite, reopen the terminal, and check its version command |
| PowerShell blocks `start.ps1` | Follow the direct CLI/Python startup commands rather than weakening a managed policy |
| Port already in use | Check whether this app is already running; otherwise choose another free port |
| Browser cannot connect | Keep the app terminal open, check its printed loopback URL/port and startup errors, and avoid proxies |
| `Invalid session` after restart | Reload the page; the per-launch token changed |
| Missing subscriptions | Verify CLI account/tenant, refresh the subscription cache, and reconnect; Portal sign-in can be a different account |
| `az login`, `AADSTS`, or expired-token errors | Reauthenticate in a terminal for the relevant tenant, satisfy policy prompts, and reconnect |
| `MissingRegistration... Microsoft.Quota` | Obtain permission, explicitly register the provider for that subscription, wait, and retry |
| `AuthorizationFailed` / forbidden | Ask your administrator for the specific necessary role; do not assume a visible row grants write access |
| Unsupported provider, bad request, or empty quotas | Record as a coverage gap; use current service-specific docs or Azure Portal, not an unlimited-capacity assumption |
| SQLDB limits appear but MI quota is missing | Search for MI-specific vCore quota rows and the coverage note; SQLDB/DW and free MI vCore-hour allowances do not establish MI hardware-generation quota |
| Redis shows a resource count and Unknown limit | Inventory is not quota usage/headroom. Verify actual service/SKU limits through current service documentation or Portal/support |
| The same Cosmos usage appears in multiple regions | Inspect resource ID and Account-wide metric scope; a multi-region account is not a separate regional quota in each row |
| Numeric PaaS limit cannot be selected for an increase | Service-API and inventory rows are intentionally read-only; use service Portal/support |
| New PaaS fields are absent from an old report | Start a new scoped job; opening or downloading saved results never rescans or backfills them |
| CLI extension missing or command not recognized | Run `az extension add --name quota`; review CLI/extension compatibility with current Microsoft docs |
| Slow report or throttling | Narrow selected subscriptions, regions, and providers, inspect command activity, and cancel if needed |
| Unrelated subscription in a scope | Check selected/hidden counts; use Only matches or Clear all, then review the complete subscription-ID list before starting |
| Too many unsupported providers | Reset to common quota providers or select one; avoid all-provider discovery for routine checks |
| “Nothing is happening” | Open Jobs & progress and Activity: inspect Running versus Queued, phase, elapsed time, errors, and command timeout; cancel reads if needed |
| Old results after editing a picker | Results belong to a saved job; confirm a new scoped load rather than assuming edits restart it |
| Timeout during quota submission | Check actual Azure status before retrying; it may already have reached Azure |
| Partial or interrupted workbook | Inspect job status, Errors and gaps, Scope coverage, and collection times; start a fresh report when needed |
| Disk full / database locked | Stop new work, wait for submissions, use only one app instance, and check available disk space and local file permissions |

Do not publish raw diagnostic outputs containing account metadata or credentials. This project has no promised support or maintenance service; use your normal Azure support channel for Azure service decisions.

## Development and validation

Run from the source folder:

```powershell
python -m unittest discover -s tests -v
node --check static\app.js
node --test tests\selection.test.mjs
```

Tests mock Azure CLI operations and do not request live quota changes. The browser workflow test runs when Chrome/Edge and Node.js 22+ are present; otherwise it is skipped. Passing tests do not guarantee all Azure API/provider combinations or future CLI versions.

Source map:

| Path | Responsibility |
| --- | --- |
| `app.py` | Loopback HTTP server, API guards, Azure CLI commands, and batch processing |
| `activity.py` | Command concurrency, context, timing, activity history, and cancellation signals |
| `paas.py` | CLI-first PaaS fallback, SQL/Cosmos/ACR usage, regional inventory, source and coverage normalization |
| `reporting.py` | Persisted report collection, progress, cancellation, and workbook data |
| `excel.py` | Streamed XLSX packaging and row-limit splitting |
| `static` | Browser interface, shared multi-selection model, styling, paginated results, job control, and review workflows |
| `start.ps1` | Windows prerequisite checks and startup |
| `tests` | Backend, HTTP, workbook, report-lifecycle, and browser validation |
