import assert from "node:assert/strict";

const [port, url] = process.argv.slice(2);
const targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
const target = targets.find((entry) => entry.type === "page");
const socket = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((resolve, reject) => {
  socket.addEventListener("open", resolve, { once: true });
  socket.addEventListener("error", reject, { once: true });
});
let nextId = 0;
const pending = new Map();
const errors = [];
socket.addEventListener("message", (event) => {
  const message = JSON.parse(event.data);
  if (message.method === "Runtime.exceptionThrown") errors.push(message.params.exceptionDetails.text);
  if (!message.id) return;
  const task = pending.get(message.id);
  if (!task) return;
  pending.delete(message.id);
  message.error ? task.reject(new Error(JSON.stringify(message.error))) : task.resolve(message.result);
});
function command(method, params = {}) {
  return new Promise((resolve, reject) => {
    const id = ++nextId;
    pending.set(id, { resolve, reject });
    socket.send(JSON.stringify({ id, method, params }));
  });
}
async function evaluate(expression) {
  const result = await command("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails));
  return result.result.value;
}
async function until(expression) {
  const deadline = Date.now() + 15000;
  while (Date.now() < deadline) {
    if (await evaluate(expression)) return;
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error(`Timed out: ${expression}\n${await evaluate("document.body.innerText")}`);
}

try {
  await command("Page.enable");
  await command("Runtime.enable");
  await command("Page.navigate", { url });
  await until("document.getElementById('notice')?.textContent.includes('Connected.')");
  const first = "00000000-0000-0000-0000-000000000002";
  const second = "00000000-0000-0000-0000-000000000003";
  const helpers = `
    window.testApi = async function(path, data) {
      return (await fetch('/api/' + path, {method:data?'POST':'GET',headers:{
        'X-Session-Token':document.querySelector('meta[name="session-token"]').content,
        ...(data?{'Content-Type':'application/json'}:{})},...(data?{body:JSON.stringify(data)}:{})})).json();
    };
    window.pick = function(list, id, modifiers = {}) {
      [...document.querySelectorAll('#' + list + 'List [data-value]')].find(e => e.dataset.value === id)
        .dispatchEvent(new MouseEvent('click', {bubbles:true,...modifiers}));
    };
    window.searchPicker = function(list, value) {
      const input = document.getElementById(list + 'Search');
      input.value = value; input.dispatchEvent(new Event('input',{bubbles:true}));
    };
  `;
  await evaluate(helpers);
  assert.equal(await evaluate("document.querySelectorAll('#subscriptionsList [role=option]').length"), 3);
  assert.equal(await evaluate("document.querySelectorAll('#subscriptions safe').length"), 0);
  assert.equal(await evaluate("document.querySelectorAll('#subscriptionsList [aria-selected=true]').length"), 0);
  assert.equal(await evaluate("document.querySelectorAll('#regionsList [role=option]').length"), 0);
  await evaluate("document.querySelector('nav a[href=\"#help\"]').click()");
  await until("location.hash === '#help'");
  await evaluate("[...document.querySelectorAll('#help summary')].find(e=>e.textContent.includes('Save and reuse')).click()");
  assert.equal(await evaluate("[...document.querySelectorAll('#help details')].find(e=>e.querySelector('summary').textContent.includes('Save and reuse')).open"), true);
  for (const [name, id] of [
    ["Managed Instance", "Microsoft.Sql"], ["elastic pools", "Microsoft.Sql"], ["Functions", "Microsoft.Web"],
    ["Power BI", "Microsoft.PowerBIDedicated"], ["Synapse", "Microsoft.Synapse"],
    ["Databricks", "Microsoft.Databricks"], ["Event Grid", "Microsoft.EventGrid"],
    ["Service Bus", "Microsoft.ServiceBus"], ["Container Registry", "Microsoft.ContainerRegistry"],
    ["ADLS Gen2", "Microsoft.Storage"], ["Function Apps", "Microsoft.Web"],
    ["Azure Cache for Redis", "Microsoft.Cache"], ["WAF", "Microsoft.Network"],
    ["MongoDB", "Microsoft.DocumentDB"],
  ]) {
    await evaluate(`searchPicker('providers',${JSON.stringify(name)})`);
    assert.equal(await evaluate(`Boolean(document.querySelector('#providersList [data-value="${id}"]'))`), true, name);
  }
  assert.equal(await evaluate("document.querySelector('#providersList').textContent.includes('Account usage API')"), true);
  await evaluate("searchPicker('providers','')");
  assert.equal(await evaluate("document.querySelectorAll('#providersList [aria-selected=true]').length"), 5);
  await evaluate(`
    searchPicker('subscriptions', 'Sandbox 1');
    document.querySelector('#subscriptions [data-action=only]').click();
  `);
  await until("document.querySelectorAll('#regionsList [role=option]').length === 2");
  await evaluate(`
    searchPicker('regions', 'Southeast');
    document.querySelector('#regions [data-action=only]').click();
    searchPicker('providers', 'Storage');
    document.querySelector('#providers [data-action=only]').click();
    const name = document.getElementById('selectionName');
    name.value = 'Production <safe>'; name.dispatchEvent(new Event('input',{bubbles:true}));
    document.getElementById('saveSelection').click();
  `);
  await until("document.getElementById('selectionSetStatus').textContent.includes('Saved \"Production')");
  const savedSet = await evaluate("document.getElementById('savedSelection').value");
  assert.equal(await evaluate("document.querySelectorAll('#savedSelection safe').length"), 0);
  await evaluate(`
    document.querySelector('#subscriptions [data-action=clear]').click();
    document.getElementById('applySelection').click();
  `);
  await until("document.getElementById('selectionSetStatus').textContent.includes('Applied \"Production')");
  assert.deepEqual(await evaluate("[...document.querySelectorAll('#subscriptionsList [aria-selected=true]')].map(e=>e.dataset.value)"), [first]);
  assert.deepEqual(await evaluate("[...document.querySelectorAll('#regionsList [aria-selected=true]')].map(e=>e.dataset.value)"), ["southeastasia"]);
  assert.deepEqual(await evaluate("[...document.querySelectorAll('#providersList [aria-selected=true]')].map(e=>e.dataset.value)"), ["Microsoft.Storage"]);
  assert.equal(await evaluate("(async()=> (await testApi('reports')).length)()"), 0);
  await evaluate("document.getElementById('scan').click()");
  assert.equal(await evaluate("document.getElementById('scopeDialog').open"), true);
  assert.equal(await evaluate("document.getElementById('scopeItems').textContent.includes('Sandbox 0')"), false);
  await evaluate("document.getElementById('startScope').click()");
  await until("document.getElementById('quotaCount').textContent === '1' && document.getElementById('reports').textContent.includes('Completed')");
  assert.equal(await evaluate("document.querySelector('.scope-region').textContent"), "Southeast Asia (southeastasia)");
  assert.equal(await evaluate("document.getElementById('quotaRows').textContent.includes('92')"), true);
  await evaluate("document.getElementById('prepareReport').click()");
  await evaluate("document.getElementById('startScope').click()");
  await until("(async()=>{const j=(await testApi('reports'))[0];return j.settings.kind==='report' && !['Queued','Running','Cancelling'].includes(j.status)})()");
  const report = await evaluate("(async () => (await testApi('reports'))[0])()");
  assert.deepEqual(report.settings.subscriptions, [first]);
  assert.deepEqual(report.settings.regions, ["southeastasia"]);
  assert.deepEqual(report.settings.providers, ["Microsoft.Storage"]);
  assert.equal(report.totalScopes, 1);
  await until(`document.querySelector('[data-report-download="${report.id}"]') !== null`);
  await evaluate(`
    window.downloadName = '';
    HTMLAnchorElement.prototype.click = function() { window.downloadName = this.download; };
    document.querySelector('[data-report-download="${report.id}"]').click();
  `);
  await until("window.downloadName?.endsWith('.xlsx')");
  await evaluate(`
    searchPicker('subscriptions','');
    pick('subscriptions','${first}');
    pick('subscriptions','${second}',{shiftKey:true});
    searchPicker('subscriptions','Sandbox 1');
  `);
  assert.equal(await evaluate("document.getElementById('subscriptionsCount').textContent.includes('1 selected hidden')"), true);
  await evaluate(`
    searchPicker('regions',''); pick('regions','eastus');
    searchPicker('providers',''); pick('providers','Microsoft.Compute');
    pick('providers','Microsoft.Network',{ctrlKey:true});
    document.getElementById('scan').click(); document.getElementById('startScope').click();
  `);
  await until("document.getElementById('quotaCount').textContent === '4' && document.getElementById('quotaRows').textContent.includes('Test family')");
  assert.equal(await evaluate("document.getElementById('quotaCount').textContent"), "4");
  assert.equal(await evaluate("document.getElementById('highCount').textContent"), "2");
  await until("document.querySelectorAll('.scope-error').length === 2");
  assert.equal(await evaluate("document.querySelectorAll('.scope-error').length"), 2);
  assert.equal(await evaluate("document.querySelector('.scope-region').textContent"), "East US (eastus)");
  assert.equal(await evaluate("document.getElementById('quotaRows').textContent.includes('Subscription ID:')"), true);
  await evaluate(`
    const all = document.getElementById('selectVisible');
    all.click();
    for (const input of document.querySelectorAll('[data-limit]:not(:disabled)')) {
      input.value = '20';
      input.dispatchEvent(new Event('input', {bubbles:true}));
    }
    document.getElementById('addSelected').click();
    document.getElementById('review').click();
  `);
  assert.equal(await evaluate("document.getElementById('batchCount').textContent"), "2");
  assert.equal(await evaluate("document.getElementById('reviewDialog').open"), true);
  assert.equal(await evaluate("document.querySelectorAll('#reviewItems .basket-row').length"), 2);
  await evaluate("document.getElementById('submitBatch').click()");
  await until("document.querySelectorAll('#history .Submitted').length === 2");
  assert.equal(await evaluate("document.getElementById('batchCount').textContent"), "0");
  await evaluate("document.getElementById('checkStatus').click()");
  await until("document.getElementById('azureStatus').textContent.includes('Succeeded')");
  await command("Page.reload");
  await until("document.querySelectorAll('#history .Submitted').length === 2");
  await until("document.getElementById('notice')?.textContent.includes('Connected.')");
  await evaluate(helpers);
  await until(`Boolean(document.querySelector('#savedSelection option[value="${savedSet}"]'))`);
  const unavailable = await evaluate(`testApi('selection-sets',{name:'Unavailable tenant',subscriptions:['00000000-0000-0000-0000-000000000004'],regions:['eastus']})`);
  await command("Page.reload");
  await until("document.getElementById('notice')?.textContent.includes('Connected.')");
  await evaluate(helpers);
  await until(`Boolean(document.querySelector('#savedSelection option[value="${unavailable.id}"]'))`);
  await evaluate(`
    document.getElementById('savedSelection').value='${unavailable.id}';
    document.getElementById('savedSelection').dispatchEvent(new Event('change'));
    document.getElementById('applySelection').click();
  `);
  await until("document.getElementById('selectionSetStatus').textContent.includes('Set not applied')");
  assert.equal(await evaluate("document.querySelectorAll('#subscriptionsList [aria-selected=true]').length"), 0);
  await evaluate(`
    window.confirm=()=>true;
    document.getElementById('deleteSelection').click();
  `);
  await until(`!document.querySelector('#savedSelection option[value="${unavailable.id}"]')`);
  await evaluate(`
    document.getElementById('savedSelection').value='${savedSet}';
    document.getElementById('savedSelection').dispatchEvent(new Event('change'));
    document.getElementById('deleteSelection').click();
  `);
  await until("document.querySelectorAll('#savedSelection option').length === 1");
  assert.equal(await evaluate("(async()=> (await testApi('selection-sets')).length)()"), 0);
  assert.equal(await evaluate("document.getElementById('quotaCount').textContent"), "0");
  await evaluate(`
    pick('subscriptions','${first}');
  `);
  await until("document.querySelectorAll('#regionsList [role=option]').length === 2");
  await evaluate(`
    pick('regions','eastus'); pick('providers','Microsoft.MachineLearningServices');
    document.getElementById('prepareReport').click(); document.getElementById('startScope').click();
  `);
  await until("(async()=> (await testApi('activity')).active.some(c=>c.phase==='Reading quota limits'))()");
  const cancelling = await evaluate("(async()=> (await testApi('reports'))[0])()");
  await until(`document.querySelector('[data-report-cancel="${cancelling.id}"]') !== null`);
  await evaluate(`document.querySelector('[data-report-cancel="${cancelling.id}"]').click()`);
  await until(`(async()=> (await testApi('reports')).find(j=>j.id==='${cancelling.id}').status==='Cancelled')()`);
  await until("(async()=> (await testApi('activity')).active.length === 0)()");
  await evaluate("document.getElementById('prepareReport').click(); document.getElementById('startScope').click()");
  await until("(async()=> (await testApi('activity')).active.some(c=>c.phase==='Reading quota limits'))()");
  const stopAll = await evaluate("(async()=> (await testApi('reports'))[0])()");
  assert.notEqual(stopAll.id, cancelling.id);
  await until("!document.getElementById('stopReads').disabled");
  await evaluate("document.getElementById('stopReads').click()");
  await until(`(async()=> (await testApi('reports')).find(j=>j.id==='${stopAll.id}').status==='Cancelled')()`);
  await until("(async()=> (await testApi('activity')).active.length === 0)()");
  await evaluate(`
    searchPicker('providers',''); pick('providers','Microsoft.Sql');
    document.getElementById('scan').click(); document.getElementById('startScope').click();
  `);
  await until("document.getElementById('quotaRows').textContent.includes('Regional vCore quota for SQLDB')");
  assert.equal(await evaluate("document.getElementById('quotaRows').textContent.includes('NOT SQL MI quota')"), true);
  assert.equal(await evaluate("document.getElementById('quotaRows').textContent.includes('Microsoft.Sql subscription usages API')"), true);
  assert.equal(await evaluate("document.getElementById('highCount').textContent"), "0");
  assert.equal(await evaluate("document.getElementById('quotaRows').textContent.includes('100% used')"), false);
  assert.equal(await evaluate("document.querySelectorAll('#quotaRows input:not(:disabled)').length"), 0);
  assert.deepEqual(errors, []);
  console.log("Browser flow passed: no hidden default, searchable ranges, exact scope reports, partial errors, batching, saved jobs, Excel download, live progress and in-flight cancellation.");
} finally {
  await command("Browser.close").catch(() => {});
  socket.close();
}
