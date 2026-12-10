# Disclaimer and usage conditions

## Independent, as-is utility

Azure Quota Desk is an independent local utility, not an official Microsoft support tool. No Microsoft or GitHub endorsement, certification, support commitment, or service-level agreement is implied. Azure, Microsoft, and GitHub names and marks belong to their respective owners.

The application and documentation are provided **"as is" and "as available"**, without warranties or guarantees of any kind, express or implied, including accuracy, completeness, availability, security, merchantability, fitness for a particular purpose, or non-infringement. Testing does not guarantee that the application is free of defects.

To the extent permitted by applicable law, authors and contributors are not liable for loss, damage, service interruption, missed capacity, financial costs, or other consequences arising from use of or reliance on this utility. Nothing here excludes rights or liabilities that applicable law does not allow to be excluded.

## Authorization and changes to Azure

Use the application only for accounts and subscriptions you are authorized to access and administer. Follow your organization's security, privacy, change-management, data-handling, and acceptable-use policies. Do not use it to bypass Azure permissions, approval processes, or service limits.

You are responsible for reviewing the signed-in Azure CLI account, tenant, subscription IDs, providers, regions, quota resource names, and requested total limits before confirming actions.

- Browsing quotas, checking status, and generating reports perform Azure read operations; reports also write data locally.
- Registering `Microsoft.Quota` is an explicit Azure configuration change and requires appropriate authorization.
- Confirming a batch submits quota increase requests to Azure. Batches are not atomic; some items can succeed while others fail.
- A timeout or interrupted submission can have an uncertain outcome. Check Azure request status before retrying. Do not assume a reported failure means Azure received no request.
- The application does not implement resource deployment. A quota request is not a deployment, reservation, or purchase of capacity.
- Cancel job and Stop all reads control read operations only. They do not cancel quota writes or reverse operations already received by Azure. Closing the browser does not cancel server-side work.

Azure decides whether requests are accepted, approved, rejected, or require manual review. A selectable row or API-eligible quota does not prove that your account has permission to request an increase.

## No completeness, freshness, or capacity guarantee

The Microsoft.Quota interface does not expose every service's quotas. An exhaustive report means attempting the provider and region catalogs available to the application, not guaranteeing discovery of every Azure limit or every tenant you can potentially access.

Service-specific readers do not provide universal PaaS quota coverage. Inventory counts are not quota usage or headroom. Account/subscription-wide values are not regional and must not be summed across regions. Informational allowances/countdowns are not consumed quota. Detailed Cosmos/registry reads are capped at 25 resources per scope with partial-coverage warnings. Service-API rows are read-only here; use the relevant service Portal/support for changes.

Reports are limited by the current Azure CLI sign-in and cached subscription list, permissions, service/API support, registration, regional availability, connectivity, timeouts, and throttling. Empty, unknown, missing, skipped, blocked, failed, cancelled, or interrupted results must not be interpreted as zero usage, unlimited quota, or complete coverage.

Long-running reports collect different rows at different times. Local history can be stale. Compare identical subscription IDs, providers, region codes, data sources, resource IDs, and metric names/scopes, check UTC collection times, and verify important decisions against current Azure data and service documentation.

An approved quota increase does not reserve or guarantee physical deployment capacity or resource availability.

## Cost and operational impact

Quota increase requests themselves are generally free; deployed or consumed Azure resources remain subject to normal charges and your agreement with Microsoft. Increasing limits may permit greater future consumption and cost.

Large scans can run for hours or days, generate substantial management-plane traffic, encounter throttling, and consume local CPU, network, storage, and disk space. Start with a small scope, monitor progress, and cancel collection when appropriate. Keep the application running until intended work finishes.

## Local access, credentials, and data

This is a **trusted, single-user, local-machine tool**, not a hardened public or multi-user service. Loopback binding, a per-launch token, and host/origin checks are not a per-user authentication boundary. Other local users or processes that can access its port may be able to operate it with the Azure CLI privileges of the process running the application.

Do not expose it through a public/private shared proxy, tunnel, shared remote session, or port forwarding. Do not run it on a machine you do not trust. Use least privilege and protect access to the operating-system account.

Credentials are managed by Azure CLI and Microsoft sign-in; do not share the Azure CLI profile or credential store. The app does not intentionally export Azure access tokens to the browser or workbook. Azure CLI and Azure services may apply their own telemetry, logging, and retention policies.

Local SQLite data and downloaded Excel workbooks can contain subscription names and IDs, tenant IDs, saved selection-set names and region choices, resource names/IDs, quota details, usage, errors, request responses, and timestamps. These are potentially sensitive account and operational metadata. They are not encrypted by the application. Apply appropriate access controls, disk encryption where required, retention, backup, and secure-sharing procedures.

Private history and saved sets default to `%LOCALAPPDATA%\AzureQuotaDesk`, outside the source folder. The `.gitignore` file helps prevent accidental git inclusion; it does not protect a manually copied folder or ZIP. Share only reviewed source files and the supplied demo-only guide. Do not include the private data directory, legacy `.data`, workbooks, screenshots containing account information, CLI profiles, credentials, or other local artifacts.

## Distribution and support

This notice is not a software license and does not grant redistribution rights. No distribution license has been selected in this project. The code owner should confirm ownership and applicable organizational requirements and choose a suitable license before public or broad distribution. Obtain appropriate review for your intended use.

No ongoing maintenance or support is promised by this notice. For Azure service limits, billing, permissions, or approval decisions, consult current Microsoft documentation and your Azure administrator or normal Azure support channel. Do not include credentials or unredacted account metadata in public issue reports.
