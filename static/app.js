import { ScopePicker, escapeHtml } from "./selection.js";

const $ = (id) => document.getElementById(id);
const token = document.querySelector('meta[name="session-token"]').content;
const common = ["Microsoft.Compute", "Microsoft.Network", "Microsoft.App", "Microsoft.Storage", "Microsoft.MachineLearningServices"];
const popular = {
  "Microsoft.Compute": ["Virtual machines & vCPUs", "Compute"],
  "Microsoft.Network": ["Networking: VNet & Application Gateway", "Network, AAG, WAF, load balancers, public IPs"],
  "Microsoft.App": ["Container Apps", "Managed environments"],
  "Microsoft.Storage": ["Storage accounts & ADLS Gen2", "Data Lake Storage"],
  "Microsoft.MachineLearningServices": ["Machine Learning", "ML compute"],
  "Microsoft.Sql": ["SQL Database & Managed Instance", "SQL logical servers, elastic pools, Business Critical; regional usage API + MI coverage checks"],
  "Microsoft.Web": ["App Service, Web Apps & Functions", "App Service plans, Function Apps; quota-API coverage varies"],
  "Microsoft.Cache": ["Redis / Azure Cache for Redis", "Redis / Managed Redis resource counts when quota API is unavailable; limits remain unknown"],
  "Microsoft.Cdn": ["Front Door / CDN", "Quota-API coverage varies"],
  "Microsoft.Insights": ["Application Insights", "App Insights; quota-API coverage varies"],
  "Microsoft.DocumentDB": ["Cosmos DB / MongoDB", "Account usage API fallback; account-wide, not regional RU or subscription account quota"],
  "Microsoft.PowerBIDedicated": ["Power BI Embedded", "Quota-API coverage varies"],
  "Microsoft.Synapse": ["Azure Synapse workspaces", "Quota-API coverage varies"],
  "Microsoft.Databricks": ["Azure Databricks", "Quota-API coverage varies; VM-family limits may be under Compute"],
  "Microsoft.EventGrid": ["Event Grid", "Quota-API coverage varies"],
  "Microsoft.ServiceBus": ["Service Bus", "Quota-API coverage varies"],
  "Microsoft.ContainerRegistry": ["Azure Container Registry", "ACR; per-registry usage fallback, read-only"],
};
const providerItems = (ids = []) => [...new Set([...Object.keys(popular), ...ids])].map((id) => ({
  id, label: popular[id]?.[0] || id.replace("Microsoft.", ""),
  detail: `${id}${popular[id] ? ` · ${popular[id][1]}` : " · Advanced namespace; quota-API coverage varies"}`,
})).sort((a, b) => Number(!popular[a.id]) - Number(!popular[b.id]) ||
  Number(!common.includes(a.id)) - Number(!common.includes(b.id)) || a.label.localeCompare(b.label));
const activeStatus = (status) => ["Queued", "Running", "Cancelling"].includes(status);
const number = (v) => v == null ? "Unknown" : v.toLocaleString();
const keyOf = (r) => [r.subscription, r.provider, r.region, r.source || "Microsoft.Quota", r.resourceId || "", r.name].join("|");
const scopeOf = (r) => [r.subscription, r.provider, r.region].join("|");
const regionName = (r) => r.regionLabel ? `${r.regionLabel} (${r.region})` : r.region;
const state = { subscriptions: [], catalog: null, catalogSub: null, catalogVersion: 0, catalogPending: false,
  jobs: [], current: null, page: 0, limit: 100, resultVersion: 0, resultSignature: "", pageRows: new Map(),
  selected: new Map(), drafts: new Map(), basket: new Map(), scopes: new Map(), pending: null,
  submitting: false, starting: false, connected: false, activeCommands: [], polling: false,
  selectionSets: [], savedBusy: false };

async function api(path, data) {
  const response = await fetch(`/api/${path}`, { method: data ? "POST" : "GET",
    headers: { "X-Session-Token": token, ...(data ? { "Content-Type": "application/json" } : {}) },
    ...(data ? { body: JSON.stringify(data) } : {}) });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || `Request failed (${response.status})`);
  return result;
}
function notice(message, error = false) {
  $("notice").textContent = message; $("notice").className = error ? "error" : ""; $("notice").hidden = !message;
}
const subscriptions = new ScopePicker("subscriptions", () => { scopeChanged(); queueCatalog(); }, scopeChanged);
const regions = new ScopePicker("regions", scopeChanged, scopeChanged);
const providers = new ScopePicker("providers", scopeChanged, scopeChanged);
providers.model.predicate = (item) => Boolean(popular[item.id]);
providers.setItems(providerItems());
providers.model.selected = new Set(common); providers.render();

function scopeChanged() {
  const subs = subscriptions.values(), regs = regions.values(), services = providers.values();
  const count = subs.length * regs.length * services.length;
  $("selectionSummary").textContent = `${subs.length} subscriptions × ${regs.length} regions × ${services.length} providers = ${number(count)} scope checks`;
  const hidden = subscriptions.model.hiddenCount() + regions.model.hiddenCount() + providers.model.hiddenCount();
  $("hiddenSelectionWarning").hidden = !hidden;
  $("hiddenSelectionWarning").textContent = `${hidden} selected items are hidden by search. Review selected items, or use Only matches to remove hidden selections.`;
  $("scan").disabled = !count || state.catalogPending || state.starting;
  const reportReady = subs.length && (regs.length || $("reportAllRegions").checked) && (services.length || $("reportAllProviders").checked);
  $("prepareReport").disabled = !reportReady || state.catalogPending || state.starting;
  $("saveSelection").disabled = !subs.length || !regs.length || state.catalogPending || state.savedBusy || !$("selectionName").value.trim();
  $("applySelection").disabled = !state.connected || !$("savedSelection").value || state.savedBusy;
  $("deleteSelection").disabled = !$("savedSelection").value || state.savedBusy;
}

async function refreshSelectionSets(selected = $("savedSelection").value) {
  state.selectionSets = await api("selection-sets");
  $("savedSelection").innerHTML = '<option value="">Choose a saved set...</option>' + state.selectionSets.map((set) =>
    `<option value="${escapeHtml(set.id)}">${escapeHtml(set.name)} (${set.subscriptions.length} subs, ${set.regions.length} regions)</option>`).join("");
  if (state.selectionSets.some((set) => set.id === selected)) $("savedSelection").value = selected;
  scopeChanged();
}
async function saveSelection() {
  const data = { name: $("selectionName").value.trim(), subscriptions: subscriptions.values(), regions: regions.values() };
  if (!data.name || !data.subscriptions.length || !data.regions.length) return;
  data.replace = state.selectionSets.some((set) => set.name.toLowerCase() === data.name.toLowerCase());
  if (data.replace &&
      !window.confirm(`Replace saved set "${data.name}" with the current subscriptions and regions?`)) return;
  state.savedBusy = true; scopeChanged();
  try {
    const saved = await api("selection-sets", data);
    await refreshSelectionSets(saved.id);
    $("selectionName").value = saved.name;
    $("selectionSetStatus").textContent = `Saved "${saved.name}" locally. No Azure scan was started.`;
  } catch (error) { $("selectionSetStatus").textContent = `Could not save: ${error.message}`; }
  finally { state.savedBusy = false; scopeChanged(); }
}
async function applySelection() {
  const saved = state.selectionSets.find((set) => set.id === $("savedSelection").value);
  if (!saved) return;
  const available = new Set(state.subscriptions.filter((s) => s.state === "Enabled").map((s) => s.id));
  const missing = saved.subscriptions.filter((id) => !available.has(id));
  if (missing.length) {
    $("selectionSetStatus").textContent = `Set not applied: ${missing.length} saved subscriptions are unavailable or disabled. Reconnect to the correct account/tenant. Current choices are unchanged.`;
    return;
  }
  state.savedBusy = true; clearTimeout(catalogTimer);
  $("selectionSetStatus").textContent = `Applying "${saved.name}" and validating its region catalog...`;
  try {
    subscriptions.model.selected = new Set(saved.subscriptions);
    subscriptions.model.query = ""; subscriptions.search.value = ""; subscriptions.render();
    regions.model.selected.clear(); regions.render();
    const expected = subscriptions.values().join("|");
    const loaded = await loadCatalog(subscriptions.values()[0]);
    if (!loaded || subscriptions.values().join("|") !== expected) {
      $("selectionSetStatus").textContent = "Set not fully applied: catalog discovery failed or your selection changed. Review current choices before loading.";
      return;
    }
    const availableRegions = new Set(regions.model.items.map((r) => r.id));
    const missingRegions = saved.regions.filter((id) => !availableRegions.has(id));
    regions.model.selected = new Set(saved.regions.filter((id) => availableRegions.has(id)));
    regions.model.query = ""; regions.search.value = ""; regions.render();
    $("selectionSetStatus").textContent = `Applied "${saved.name}". Providers are unchanged; no quota scan started.${missingRegions.length ? ` ${missingRegions.length} saved regions are not advertised by the catalog subscription and were not selected: ${missingRegions.join(", ")}. Review before loading.` : ""}`;
  } catch (error) { $("selectionSetStatus").textContent = `Could not apply: ${error.message}`; }
  finally { state.savedBusy = false; scopeChanged(); }
}

let catalogTimer;
function queueCatalog() {
  clearTimeout(catalogTimer);
  const anchor = subscriptions.values()[0];
  if (!anchor) {
    state.catalogVersion++; state.catalogPending = false; state.catalogSub = null;
    state.catalog = null; regions.setItems([]);
    $("catalogStatus").textContent = "Choose a subscription to load its region catalog."; scopeChanged(); return;
  }
  if (state.catalogSub === anchor && state.catalog) return;
  state.catalogPending = true; scopeChanged();
  catalogTimer = setTimeout(() => loadCatalog(anchor), 150);
}
async function loadCatalog(subscription, refresh = false) {
  const version = ++state.catalogVersion;
  state.catalogPending = true; scopeChanged();
  const name = state.subscriptions.find((s) => s.id === subscription)?.name || subscription;
  $("catalogStatus").textContent = `Loading catalog for ${name}… See Activity for command progress.`;
  try {
    const catalog = await api(`catalog?subscription=${encodeURIComponent(subscription)}${refresh ? "&refresh=1" : ""}`);
    if (version !== state.catalogVersion || subscriptions.values()[0] !== subscription) return false;
    state.catalog = catalog; state.catalogSub = subscription;
    regions.setItems(catalog.regions.map((r) => ({ id: r.name, label: r.label, detail: r.name }))
      .sort((a, b) => a.label.localeCompare(b.label)));
    providers.setItems(providerItems(catalog.providers));
    $("catalogStatus").textContent = `Catalog: ${name}. No region selected automatically. Results for other selected subscriptions are validated separately.`;
    return true;
  } catch (error) {
    if (version === state.catalogVersion) {
      state.catalogSub = null; state.catalog = null; regions.setItems([]);
      $("catalogStatus").textContent = `Catalog unavailable: ${error.message}`;
      notice(error.message, true);
    }
    return false;
  } finally { if (version === state.catalogVersion) { state.catalogPending = false; scopeChanged(); } }
}
async function connect() {
  $("connect").disabled = true;
  try {
    $("connectionStatus").textContent = "Connecting…";
    state.subscriptions = await api("subscriptions"); state.connected = true;
    subscriptions.setItems(state.subscriptions.map((s) => ({ id: s.id, label: s.name,
      detail: `${s.id} · ${s.state}`, disabled: s.state !== "Enabled" })).sort((a, b) => a.label.localeCompare(b.label)));
    $("connectionStatus").textContent = `${state.subscriptions.length} subscriptions available`;
    $("registerSub").innerHTML = '<option value="">Choose a subscription explicitly…</option>' +
      state.subscriptions.filter((s) => s.state === "Enabled").map((s) => `<option value="${escapeHtml(s.id)}">${escapeHtml(s.name)} (${escapeHtml(s.id)})</option>`).join("");
    notice("Connected. Choose subscriptions and regions. Nothing is selected or fetched automatically beyond subscription discovery.");
    if (subscriptions.values().length) await loadCatalog(subscriptions.values()[0], true);
  } catch (error) { $("connectionStatus").textContent = "Connection failed"; notice(error.message, true); }
  finally { $("connect").disabled = false; scopeChanged(); }
}

function plan(kind) {
  const subs = subscriptions.values(), regs = regions.values(), services = providers.values();
  const allRegions = kind === "report" && $("reportAllRegions").checked;
  const allProviders = kind === "report" && $("reportAllProviders").checked;
  if (!subs.length || (!allRegions && !regs.length) || (!allProviders && !services.length)) {
    notice("Choose subscriptions, regions, and quota providers first.", true); return;
  }
  const payload = { kind, subscriptions: [...subs], regions: allRegions ? "all" : [...regs],
    providers: allProviders ? "all" : [...services], quotaFilter: $("quotaFilter").value.trim() };
  state.pending = payload;
  const count = subs.length * (allRegions ? state.catalog?.regions.length || 0 : regs.length) *
    (allProviders ? state.catalog?.providers.length || 0 : services.length);
  $("scopeDialogTitle").textContent = kind === "scan" ? "Review quota load" : "Review Excel report";
  $("startScope").textContent = kind === "scan" ? "Start quota load" : "Start Excel report";
  $("scopePlan").textContent = `${subs.length} explicitly selected subscriptions, ${allRegions ? "all per-subscription regions" : `${regs.length} selected regions`}, ${allProviders ? "all provider namespaces" : `${services.length} selected providers`}. ${allRegions || allProviders ? "Estimated" : "Exact"} scope checks: ${number(count)}. ${count > 100 ? "This is a broad selection and may be slow; reduce the scope for a quick check." : "This is a read-only operation."}${payload.quotaFilter ? ` Quota name filter: ${payload.quotaFilter}.` : ""}`;
  const items = (title, values, names) => `<h3>${title}</h3><ul>${values.map((id) => `<li>${escapeHtml(names(id))} <small>${escapeHtml(id)}</small></li>`).join("")}</ul>`;
  $("scopeItems").innerHTML = items("Subscriptions", subs, (id) => state.subscriptions.find((s) => s.id === id)?.name || id) +
    (allRegions ? "<h3>Regions</h3><p>All advertised regions per selected subscription (slow, explicit opt-in).</p>" :
      items("Regions", regs, (id) => regions.model.items.find((r) => r.id === id)?.label || id)) +
    (allProviders ? "<h3>Providers</h3><p>Every advertised namespace, including many unsupported quota scopes (very slow, explicit opt-in).</p>" :
      items("Providers", services, (id) => id));
  $("scopeError").textContent = ""; $("scopeDialog").showModal();
}
async function startScope() {
  if (!state.pending || state.starting) return;
  state.starting = true; $("startScope").disabled = true; scopeChanged();
  try {
    const job = await api("reports", state.pending);
    state.jobs = [job, ...state.jobs.filter((j) => j.id !== job.id)]; renderJobs();
    state.current = job.id; state.page = 0; state.resultSignature = ""; state.selected.clear(); state.scopes.clear();
    $("scopeDialog").close(); state.pending = null;
    notice("Job started. Watch Jobs & progress and Live Azure command activity. Cancel stops read work and keeps partial results.");
    $("jobs").scrollIntoView({ behavior: "smooth" }); await pollNow();
  } catch (error) { $("scopeError").textContent = error.message; }
  finally { state.starting = false; $("startScope").disabled = false; scopeChanged(); }
}

function jobScope(job) {
  const s = job.settings;
  return `${s.subscriptions === "all" ? "All accessible" : s.subscriptions.length} subscriptions · ${s.regions === "all" || !s.regions ? "All" : s.regions.length} regions · ${Array.isArray(s.providers) ? s.providers.length : s.providers === "common" ? 5 : "All"} providers${s.quotaFilter ? ` · Quota filter: ${s.quotaFilter}` : ""}`;
}
function renderJobs() {
  $("reports").innerHTML = state.jobs.map((job) => {
    const total = job.plannedScopes || job.totalScopes;
    const active = activeStatus(job.status);
    const ratio = total ? Math.min(1, job.completedScopes / total) : 0;
    return `<article class="job-row" data-job="${escapeHtml(job.id)}"><div class="section-title"><div><strong>${job.settings.kind === "scan" ? "Quota load" : "Excel report"} · ${escapeHtml(new Date(job.created).toLocaleString())}</strong> <span class="badge ${escapeHtml(job.status.split(" ")[0])}">${escapeHtml(job.status)}</span></div><div class="actions"><button class="quiet" data-view="${escapeHtml(job.id)}">View results</button><button class="quiet" data-report-download="${escapeHtml(job.id)}">${active ? "Partial Excel" : "Download Excel"}</button>${active ? `<button class="danger" data-report-cancel="${escapeHtml(job.id)}" ${job.status === "Cancelling" ? "disabled" : ""}>${job.status === "Cancelling" ? "Stopping…" : "Cancel job"}</button>` : ""}</div></div><progress max="1" value="${ratio}" aria-label="Job scope progress"></progress><p>${number(job.completedScopes)} / ${number(total)} scope checks accounted for${!job.plannedScopes ? " (total grows during discovery)" : ""} · ${number(job.quotaCount)} quota rows · ${number(job.issueCount)} coverage messages</p><p class="message">${escapeHtml(job.message)}</p><small>${escapeHtml(jobScope(job))} · ID ${escapeHtml(job.id)}</small></article>`;
  }).join("") || '<p class="hint">No jobs yet. Choose a scope and start a load or report. No Azure scan runs automatically.</p>';
}
function renderActivity(activity) {
  state.activeCommands = activity.active;
  $("activityCount").textContent = activity.active.length ? `${activity.active.length} running / queued` : "Idle";
  const row = (r, running) => `<div class="command-row"><div class="section-title"><div><strong>${escapeHtml(r.phase)}</strong> <span class="badge ${escapeHtml(r.status)}">${escapeHtml(r.status)}</span> <small>${number(r.elapsed)}s elapsed${running ? ` · ${r.timeout}s command timeout` : ""}</small></div>${running && r.canCancel ? `<button class="quiet" data-cancel-command="${escapeHtml(r.id)}">${r.jobId ? "Stop owning job" : "Cancel read"}</button>` : ""}</div><small>${escapeHtml(r.scope || r.subscription || "Subscription discovery")} ${r.jobId ? `· Job ${escapeHtml(r.jobId.slice(0, 8))}` : ""}</small>${r.message ? `<p class="message">${escapeHtml(r.message)}</p>` : ""}</div>`;
  $("activeCommands").innerHTML = activity.active.map((r) => row(r, true)).join("") || '<p class="hint">No Azure commands running.</p>';
  $("recentCommands").innerHTML = activity.recent.map((r) => row(r, false)).join("") || '<p class="hint">No commands in this app session.</p>';
  $("stopReads").disabled = !activity.active.some((r) => r.canCancel) && !state.jobs.some((j) => activeStatus(j.status));
}
let pollTimer;
async function pollNow() {
  if (state.polling) return;
  state.polling = true;
  try {
    const [jobs, activity] = await Promise.all([api("reports"), api("activity")]);
    state.jobs = jobs; renderJobs(); renderActivity(activity);
    if (state.current) {
      const current = jobs.find((j) => j.id === state.current);
      const signature = current ? `${current.id}|${current.quotaCount}|${current.status}|${current.completedScopes}` : "";
      if (signature !== state.resultSignature && !$("quotaRows").contains(document.activeElement)) {
        state.resultSignature = signature; await loadResults();
      }
    }
  } catch (error) { notice(`Progress unavailable: ${error.message}. Refresh or reconnect; do not assume the job stopped.`, true); }
  finally {
    state.polling = false; clearTimeout(pollTimer);
    pollTimer = setTimeout(pollNow, state.jobs.some((j) => activeStatus(j.status)) || state.activeCommands.length ? 2000 : 8000);
  }
}
async function loadResults() {
  if (!state.current) return;
  const version = ++state.resultVersion;
  const params = new URLSearchParams({ offset: state.page * state.limit, limit: state.limit, q: $("filter").value, high: $("highOnly").checked ? "1" : "0" });
  try {
    const result = await api(`reports/${state.current}/results?${params}`);
    if (version !== state.resultVersion) return;
    if (result.total && result.offset >= result.total) { state.page = 0; return loadResults(); }
    state.pageRows = new Map(result.rows.map((r) => [keyOf(r), r]));
    $("quotaCount").textContent = number(result.quotaCount); $("highCount").textContent = number(result.highCount);
    $("scopeSummary").textContent = `Showing saved job ${result.job.id.slice(0, 8)} (${result.job.status}): ${jobScope(result.job)}. This is not a live preview of your current selection.`;
    renderRows(result.rows);
    $("pageStatus").textContent = result.total ? `${number(result.offset + 1)}–${number(result.offset + result.rows.length)} of ${number(result.total)} matching rows · ${state.limit} per page` : "No matching rows collected";
    $("previousPage").disabled = state.page === 0;
    $("nextPage").disabled = result.offset + result.rows.length >= result.total;
    $("errorsPanel").hidden = !result.issues.length;
    $("errorsTitle").textContent = `Scope messages (${result.job.issueCount} total; latest ${result.issues.length} shown)`;
    $("scanErrors").innerHTML = result.issues.map((r) => `<div class="scope-error"><strong>${escapeHtml(r.status)} · ${escapeHtml(r.subscriptionName)}</strong><br>${escapeHtml(r.subscription)} · ${escapeHtml(r.provider)} · ${escapeHtml(regionName(r))}<br>${escapeHtml(r.message)}</div>`).join("");
    for (const r of result.rows) state.scopes.set(scopeOf(r), r);
    const previous = $("statusScope").value;
    $("statusScope").innerHTML = [...state.scopes].map(([key, r]) => `<option value="${escapeHtml(key)}">${escapeHtml(r.subscriptionName)} · ${escapeHtml(r.provider)} · ${escapeHtml(regionName(r))}</option>`).join("");
    if (state.scopes.has(previous)) $("statusScope").value = previous;
  } catch (error) { notice(error.message, true); }
}
function renderRows(rows = [...state.pageRows.values()]) {
  $("empty").hidden = rows.length > 0;
  $("quotaRows").innerHTML = rows.map((r) => {
    const key = keyOf(r), escaped = escapeHtml(key);
    const percent = r.utilizationApplicable !== false && r.usage != null && r.limit > 0 ? `${Math.round(r.usage / r.limit * 100)}% used` : "";
    const provenance = `<br>Source: ${escapeHtml(r.source || "Microsoft.Quota")} · ${escapeHtml(r.measurementKind || "Quota")} · ${escapeHtml(r.metricScope || "Regional")}${r.resourceName ? `<br>Resource: ${escapeHtml(r.resourceName)} · ${escapeHtml(r.resourceId)}` : ""}${r.message ? `<br>${escapeHtml(r.message)}` : ""}`;
    return `<tr><td><input type="checkbox" aria-label="Select ${escapeHtml(r.label)}" data-row="${escaped}" ${state.selected.has(key) ? "checked" : ""} ${!r.requestable ? "disabled" : ""}></td><td><strong>${escapeHtml(r.label)}</strong><span class="scope-region">${escapeHtml(regionName(r))}</span><small>${escapeHtml(r.subscriptionName)}<br>Subscription ID: ${escapeHtml(r.subscription)}<br>${escapeHtml(r.provider)} / ${escapeHtml(r.name)}${provenance}${!r.requestable ? "<br>Read-only / not eligible here; use service Portal or support." : ""}</small></td><td>${number(r.usage)}<span class="usage">${percent}</span></td><td>${number(r.limit)}<small>${escapeHtml(r.unit)}</small></td><td>${number(r.available)}</td><td><input type="number" step="1" min="${r.limit == null ? 1 : Math.floor(r.limit) + 1}" data-limit="${escaped}" value="${escapeHtml(state.drafts.get(key) || "")}" placeholder="New total" aria-label="New total limit for ${escapeHtml(r.label)}" ${!r.requestable ? "disabled" : ""}></td></tr>`;
  }).join("");
  const eligible = rows.filter((r) => r.requestable);
  $("selectVisible").checked = eligible.length > 0 && eligible.every((r) => state.selected.has(keyOf(r)));
}
function renderBasket() {
  $("batchCount").textContent = number(state.basket.size); $("review").disabled = !state.basket.size || state.submitting;
  $("basket").innerHTML = [...state.basket].map(([key, r]) => `<div class="basket-row"><div><strong>${escapeHtml(r.label)}</strong><small>${escapeHtml(r.subscriptionName)} · ${escapeHtml(r.subscription)}<br>${escapeHtml(r.provider)} · ${escapeHtml(regionName(r))}</small></div><div>${number(r.limit)} → <strong>${number(r.newLimit)}</strong> <button class="quiet" data-remove="${escapeHtml(key)}">Remove</button></div></div>`).join("") || "No requests added.";
}
function addSelected() {
  const additions = [];
  for (const [key, r] of state.selected) {
    const text = state.drafts.get(key), newLimit = Number(text);
    if (!r.requestable || !text || !Number.isSafeInteger(newLimit) || newLimit <= r.limit) return notice("Enter a new total limit greater than the current limit for each checked row.", true);
    additions.push([key, { ...r, newLimit }]);
  }
  if (!additions.length) return notice("Check quota rows and enter their new total limits first.", true);
  if (new Set([...state.basket.keys(), ...additions.map(([key]) => key)]).size > 100) return notice("A batch supports at most 100 requests.", true);
  for (const [key, row] of additions) state.basket.set(key, row);
  state.selected.clear(); renderRows(); renderBasket(); notice(`${additions.length} items added to the increase batch. Nothing submitted yet.`);
}
async function refreshHistory() {
  const batches = await api("batches");
  $("history").innerHTML = batches.map((batch) => `<details open><summary>${escapeHtml(new Date(batch.created).toLocaleString())} · ${batch.items.length} requests</summary>${batch.items.map((r) => `<div class="history-row"><div><strong>${escapeHtml(r.label)}</strong><small>${escapeHtml(r.subscriptionName)} · ${escapeHtml(r.provider)} · ${escapeHtml(r.region)} · ${number(r.limit)} → ${number(r.newLimit)}</small><p class="message">${escapeHtml(r.message)}</p></div><span class="badge ${escapeHtml(r.status)}">${escapeHtml(r.status)}</span></div>`).join("")}</details>`).join("") || '<p class="hint">No submitted batches.</p>';
  return batches;
}
async function submitBatch() {
  if (state.submitting) return;
  state.submitting = true; $("submitBatch").disabled = true; $("cancelReview").disabled = true;
  try {
    await api("batches", { confirmed: true, items: [...state.basket.values()] });
    state.basket.clear(); renderBasket(); $("reviewDialog").close();
    notice("Increase batch queued. Keep the app running. Stop all reads does not cancel quota writes; check Azure approval status afterward.");
    await refreshHistory();
  } catch (error) { $("batchError").textContent = `${error.message} Check history before resubmitting after a connection failure.`; }
  finally { state.submitting = false; $("submitBatch").disabled = false; $("cancelReview").disabled = false; renderBasket(); }
}
async function downloadReport(id, button) {
  button.disabled = true;
  try {
    const response = await fetch(`/api/reports/${id}/file`, { headers: { "X-Session-Token": token } });
    if (!response.ok) throw new Error((await response.json()).error || "Download failed.");
    const href = URL.createObjectURL(await response.blob()), link = document.createElement("a");
    link.href = href; link.download = `azure-quotas-${id}.xlsx`; document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(href), 30000);
  } catch (error) { notice(error.message, true); } finally { button.disabled = false; }
}
async function checkStatus() {
  const scope = state.scopes.get($("statusScope").value);
  if (!scope) return notice("View quota results first to choose an approval-status scope.", true);
  if (scope.source && scope.source !== "Microsoft.Quota") return notice("Service-specific results are read-only here. Check requests through the service Portal or Azure Support.", true);
  $("checkStatus").disabled = true; $("azureStatus").textContent = "Checking Azure…";
  const params = new URLSearchParams({ subscription: scope.subscription, provider: scope.provider, region: scope.region });
  try {
    const requests = await api(`requests?${params}`); $("azureStatus").replaceChildren();
    if (!requests.length) $("azureStatus").textContent = "Azure returned no requests for this scope.";
    for (const request of requests) {
      const prop = request.properties || request, entry = document.createElement("details"), summary = document.createElement("summary"), pre = document.createElement("pre");
      summary.textContent = `${request.name || request.id || "Request"} · ${prop.provisioningState || "Unknown"}`;
      pre.className = "message"; pre.textContent = JSON.stringify(request, null, 2); entry.append(summary, pre); $("azureStatus").append(entry);
    }
  } catch (error) { $("azureStatus").textContent = error.message; }
  finally { $("checkStatus").disabled = false; }
}

$("connect").addEventListener("click", connect);
$("scan").addEventListener("click", () => plan("scan"));
$("prepareReport").addEventListener("click", () => plan("report"));
$("cancelScope").addEventListener("click", () => { $("scopeDialog").close(); state.pending = null; });
$("startScope").addEventListener("click", startScope);
for (const id of ["reportAllRegions", "reportAllProviders"]) $(id).addEventListener("change", scopeChanged);
$("advancedProviders").addEventListener("change", () => {
  const advanced = $("advancedProviders").checked;
  providers.model.predicate = (item) => advanced || Boolean(popular[item.id]);
  if (!advanced) providers.model.selected = new Set(providers.values().filter((id) => popular[id]));
  providers.render(); scopeChanged();
});
$("commonProviders").addEventListener("click", () => {
  $("advancedProviders").checked = false; providers.model.predicate = (item) => Boolean(popular[item.id]);
  providers.model.selected = new Set(common); providers.model.query = ""; providers.search.value = "";
  providers.render(); scopeChanged();
});
$("refreshJobs").addEventListener("click", pollNow);
$("selectionName").addEventListener("input", scopeChanged);
$("savedSelection").addEventListener("change", () => {
  const saved = state.selectionSets.find((set) => set.id === $("savedSelection").value);
  $("selectionName").value = saved?.name || "";
  $("selectionSetStatus").textContent = saved ? `${saved.subscriptions.length} subscriptions and ${saved.regions.length} regions saved. Apply replaces those choices only; providers stay unchanged.` : "Choose a saved set, or name the current subscription and region selection.";
  scopeChanged();
});
$("saveSelection").addEventListener("click", saveSelection);
$("applySelection").addEventListener("click", applySelection);
$("deleteSelection").addEventListener("click", async () => {
  const saved = state.selectionSets.find((set) => set.id === $("savedSelection").value);
  if (!saved || !window.confirm(`Delete saved set "${saved.name}"? Current selections and Azure resources are unchanged.`)) return;
  state.savedBusy = true; scopeChanged();
  try {
    await api(`selection-sets/${saved.id}/delete`, {});
    await refreshSelectionSets(""); $("selectionName").value = "";
    $("selectionSetStatus").textContent = `Deleted "${saved.name}". Current choices are unchanged.`;
  } catch (error) { $("selectionSetStatus").textContent = `Could not delete: ${error.message}`; }
  finally { state.savedBusy = false; scopeChanged(); }
});
$("stopReads").addEventListener("click", async () => {
  $("stopReads").disabled = true;
  try { notice((await api("stop-reads", {})).message); await pollNow(); }
  catch (error) { notice(error.message, true); }
});
$("reports").addEventListener("click", async (event) => {
  const button = event.target.closest("button"); if (!button) return;
  if (button.dataset.reportDownload) return downloadReport(button.dataset.reportDownload, button);
  if (button.dataset.view) {
    state.current = button.dataset.view; state.page = 0; state.resultSignature = ""; state.selected.clear(); state.scopes.clear();
    await loadResults(); $("results").scrollIntoView({ behavior: "smooth" });
  }
  if (button.dataset.reportCancel) {
    button.disabled = true;
    try { await api(`reports/${button.dataset.reportCancel}/cancel`, {}); await pollNow(); }
    catch (error) { notice(error.message, true); button.disabled = false; }
  }
});
$("activeCommands").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-cancel-command]"); if (!button) return;
  button.disabled = true;
  try { await api(`activity/${button.dataset.cancelCommand}/cancel`, {}); await pollNow(); }
  catch (error) { notice(error.message, true); button.disabled = false; }
});
let filterTimer;
$("filter").addEventListener("input", () => { clearTimeout(filterTimer); state.page = 0; filterTimer = setTimeout(loadResults, 250); });
$("highOnly").addEventListener("change", () => { state.page = 0; loadResults(); });
$("previousPage").addEventListener("click", () => { if (state.page > 0) { state.page--; loadResults(); } });
$("nextPage").addEventListener("click", () => { state.page++; loadResults(); });
$("quotaRows").addEventListener("change", (event) => {
  const key = event.target.dataset.row;
  if (key) event.target.checked ? state.selected.set(key, state.pageRows.get(key)) : state.selected.delete(key);
});
$("quotaRows").addEventListener("input", (event) => { if (event.target.dataset.limit) state.drafts.set(event.target.dataset.limit, event.target.value); });
$("selectVisible").addEventListener("change", (event) => {
  for (const [key, row] of state.pageRows) if (row.requestable) event.target.checked ? state.selected.set(key, row) : state.selected.delete(key);
  renderRows();
});
$("addSelected").addEventListener("click", addSelected);
$("basket").addEventListener("click", (event) => { if (event.target.dataset.remove) { state.basket.delete(event.target.dataset.remove); renderBasket(); } });
$("review").addEventListener("click", () => {
  $("batchError").textContent = "";
  $("reviewItems").innerHTML = [...state.basket.values()].map((r) => `<div class="basket-row"><div><strong>${escapeHtml(r.label)}</strong><small>${escapeHtml(r.subscriptionName)} · ${escapeHtml(r.subscription)}<br>${escapeHtml(r.provider)} · ${escapeHtml(regionName(r))}</small></div><strong>${number(r.limit)} → ${number(r.newLimit)}</strong></div>`).join("");
  $("reviewDialog").showModal();
});
$("cancelReview").addEventListener("click", () => $("reviewDialog").close());
$("submitBatch").addEventListener("click", submitBatch);
$("refreshHistory").addEventListener("click", () => refreshHistory().catch((e) => notice(e.message, true)));
$("checkStatus").addEventListener("click", checkStatus);
$("register").addEventListener("click", async () => {
  const subscription = $("registerSub").value;
  if (!subscription) return notice("Choose the exact subscription to register first.", true);
  if (!window.confirm(`Register Microsoft.Quota on subscription ${subscription}? This changes Azure configuration and requires authorization.`)) return;
  $("register").disabled = true;
  try { notice((await api("register", { subscription, confirmed: true })).message); }
  catch (error) { notice(error.message, true); } finally { $("register").disabled = false; }
});
scopeChanged(); renderBasket(); connect(); pollNow();
refreshSelectionSets().catch((error) => { $("selectionSetStatus").textContent = `Saved sets unavailable: ${error.message}`; });
refreshHistory().catch((error) => notice(error.message, true));
setInterval(() => { if (!$("reviewDialog").open) refreshHistory().catch(() => {}); }, 10000);
