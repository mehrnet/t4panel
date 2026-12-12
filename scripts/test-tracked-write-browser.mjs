// Test the built query workspace in a network-isolated Chromium fixture.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, readFile } from "node:fs/promises";
import http from "node:http";
import { tmpdir } from "node:os";
import { extname, join } from "node:path";
import { cleanupBrowser } from "./browser-test-cleanup.mjs";

const profile = await mkdtemp(join(tmpdir(), "t4panel-tracked-browser-"));
const server = http.createServer(async (request, response) => {
  const path = new URL(request.url, "http://127.0.0.1").pathname;
  const name = path.startsWith("/assets/") && !path.includes("..") ? path.slice(1) : "index.html";
  const type = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css" }[extname(name)] ?? "application/octet-stream";
  try { response.writeHead(200, { "Content-Type": type }); response.end(await readFile(join(process.cwd(), "web/dist", name))); }
  catch { response.writeHead(404); response.end(); }
});
await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const port = server.address().port;
const chrome = spawn(process.env.CHROME_BIN || "google-chrome", [
  "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-background-networking",
  "--no-first-run", "--no-default-browser-check", "--remote-debugging-address=127.0.0.1",
  "--remote-debugging-port=0", "--user-data-dir=" + profile, "about:blank",
], { detached: process.platform !== "win32", stdio: ["ignore", "ignore", "pipe"] });
let errors = "";
let launchError;
chrome.stderr.on("data", (chunk) => { errors = (errors + chunk.toString()).slice(-8000); });
chrome.once("error", (error) => { launchError = error; });

async function until(read, label, timeout = 15000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    try { const result = await read(); if (result) return result; } catch { /* wait for startup */ }
    if (launchError) throw new Error("Chrome could not start: " + launchError.message);
    if (chrome.exitCode !== null || chrome.signalCode !== null) throw new Error("Chrome exited: " + errors);
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  throw new Error("Timed out waiting for " + label + (label === "Chrome" ? ": " + errors : ""));
}

async function connect() {
  const debugPort = await until(async () => Number((await readFile(join(profile, "DevToolsActivePort"), "utf8")).split("\n")[0]), "Chrome", 45000);
  const target = await (await fetch(`http://127.0.0.1:${debugPort}/json/new?about:blank`, { method: "PUT" })).json();
  const socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener("open", resolve, { once: true });
    socket.addEventListener("error", reject, { once: true });
  });
  let sequence = 0;
  const pending = new Map();
  socket.addEventListener("message", (event) => {
    const message = JSON.parse(event.data), task = pending.get(message.id);
    if (!task) return;
    pending.delete(message.id);
    if (message.error) task.reject(new Error(message.error.message)); else task.resolve(message.result);
  });
  function send(method, params = {}) {
    const id = ++sequence;
    return new Promise((resolve, reject) => { pending.set(id, { resolve, reject }); socket.send(JSON.stringify({ id, method, params })); });
  }
  async function evaluate(expression) {
    const result = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.text);
    return result.result.value;
  }
  return { socket, send, evaluate };
}

const setup = `
  const fixtureSession = (botId) => ({botId, zoneId:'pizza', zoneEndpoint:'https://zone.invalid',
    accessToken:'fixture', expiresAt:Date.now()+3600000});
  sessionStorage.setItem('t4panel.zone-sessions', JSON.stringify({
    accounts:[fixtureSession('8863203143'), fixtureSession('8973044179')], activeBot:'8863203143'}));
  window.confirm=(text)=>{window.__confirmation=text; return true}; window.__mode=new URL(location.href).searchParams.has('fixtureEmpty')
    ? 'empty' : sessionStorage.getItem('fixture.trackingMode') || 'ready'; window.__calls=[];
  const normalFetch = window.fetch.bind(window);
  window.fetch = async (input, init={}) => {
    const url = new URL(typeof input === 'string' ? input : input.url, location.href);
    if (url.hostname !== 'zone.invalid') return normalFetch(input, init);
    window.__calls.push({path:url.pathname,method:init.method || 'GET',body:init.body || ''});
    const bot=url.pathname.split('/')[3];
    if (url.pathname.endsWith('/writes') && !init.method) {
      if (window.__mode === 'old') return new Response('{}', {status:404});
      if (window.__mode === 'offline') throw new TypeError('simulated unavailable zone');
      return Response.json({botId:bot,available:true,cellAvailable:true,batchAvailable:true,
        ...(window.__mode === 'oldImport' ? {} : {importAvailable:true})});
    }
    if (url.pathname.endsWith('/writes') && init.method === 'POST') {
      if (window.__mode === 'old') return new Response('{}', {status:404});
      if (window.__mode === 'lost' || window.__mode === 'offline') throw new TypeError('simulated lost response');
      const body=JSON.parse(init.body);
      return Response.json({botId:bot,operationId:body.operationId,status:'unconfirmed',affectedRows:null}, {status:202});
    }
    if (url.pathname.endsWith('/writes/cell') && init.method === 'POST') {
      if (window.__mode === 'cellLost') throw new TypeError('simulated lost cell response');
      const body=JSON.parse(init.body);
      return Response.json({botId:bot,operationId:body.operationId,status:'unconfirmed',affectedRows:null}, {status:202});
    }
    if (url.pathname.endsWith('/writes/batch-delete') && init.method === 'POST') {
      if (window.__mode === 'batchLost') throw new TypeError('simulated lost delete response');
      const body=JSON.parse(init.body);
      return Response.json({botId:bot,operationId:body.operationId,status:'unconfirmed',affectedRows:null}, {status:202});
    }
    if (url.pathname.endsWith('/writes/table-import') && init.method === 'POST') {
      if (window.__mode === 'importLost') throw new TypeError('simulated lost import response');
      const body=JSON.parse(init.body);
      if (window.__mode === 'importSlow') return await new Promise(resolve => {
        window.__releaseImport=()=>resolve(Response.json({botId:bot,operationId:body.operationId,status:'completed',affectedRows:1}));
      });
      return Response.json({botId:bot,operationId:body.operationId,status:'unconfirmed',affectedRows:null}, {status:202});
    }
    if (url.pathname.endsWith('/writes/history')) {
      if (window.__mode === 'old') return new Response('{}', {status:404});
      if (window.__mode === 'invalidHistory') return Response.json({botId:bot,operationIds:['not-an-id'],limit:512});
      if (window.__mode === 'historyOffline') throw new TypeError('simulated unavailable journal');
      if (window.__mode === 'slowHistory') return await new Promise(resolve => {
        window.__releaseHistory=()=>resolve(new Response('{}', {status:401}));
      });
      if (window.__mode === 'slowCapacity' && bot === '8863203143') return await new Promise(resolve => {
        window.__releaseCapacity=()=>resolve(Response.json({botId:bot,operationIds:Array.from({length:512},(_,i)=>i.toString(16).padStart(32,'0')),limit:512}));
      });
      if (window.__mode === 'nearHistory' || window.__mode === 'fullHistory') {
        const count=window.__mode === 'nearHistory' ? 410 : 512;
        return Response.json({botId:bot,operationIds:Array.from({length:count},(_,i)=>i.toString(16).padStart(32,'0')),limit:512});
      }
      return Response.json({botId:bot,operationIds:['f'.repeat(32)],limit:512});
    }
    if (url.pathname.includes('/writes/')) {
      if (window.__mode === 'cellLost' || window.__mode === 'batchLost' || window.__mode === 'importLost') return new Response('{}', {status:404});
      return Response.json({botId:bot,operationId:url.pathname.split('/').pop(),status:'completed',affectedRows:window.__mode === 'batchDone' ? 2 : 1});
    }
    if (init.method === 'PUT' && url.pathname.includes('/v1/database/')) return Response.json({ok:true});
    if (url.pathname.endsWith('/table-import') && init.method === 'POST') {
      const body=JSON.parse(init.body);
      return Response.json({table:body.table,rows:1,applied:body.apply,schemaVerified:true,existingKeyConflicts:0});
    }
    if (url.pathname.endsWith('/rows/batch-delete') && init.method === 'POST') return Response.json({ok:true,deleted:1});
    if (url.pathname.endsWith('/query')) {
      if (window.__mode === 'empty' && init.method === 'POST') window.__created = true;
      return Response.json({columns:[],rows:[],truncated:false,readOnly:false,affectedRows:1});
    }
    if (url.searchParams.has('table')) {
      const second = Number(url.searchParams.get('offset')) === 25;
      const batch = window.__mode.startsWith('batch');
      return Response.json({columns:['id','value'],rows:[second ? ['2','second'] : ['1','old']],
        total:batch ? 26 : 1,nextOffset:batch && !second ? 25 : null,editing:{key:'id',columns:['value'],nullable:['value']}});
    }
    if (window.__mode === 'empty') return Response.json(window.__created
      ? {tables:['new_table'],rowCounts:{new_table:0},total:1,nextOffset:null}
      : {tables:[],rowCounts:{},total:0,nextOffset:null});
    return Response.json({tables:['items'],rowCounts:{items:1},total:1,nextOffset:null});
  };
`;

let client;
try {
  client = await connect();
  await client.send("Page.enable");
  await client.send("Page.addScriptToEvaluateOnNewDocument", { source: setup });
  const open = async (bot) => {
    await client.send("Page.navigate", { url: `http://127.0.0.1:${port}/${bot}/database?table=items` });
    await until(() => client.evaluate("[...document.querySelectorAll('.database-modes button')].some(x => x.textContent === 'Query')"), "query tab");
    await client.evaluate("[...document.querySelectorAll('.database-modes button')].find(x => x.textContent === 'Query').click()");
    await until(() => client.evaluate("!!document.querySelector('#database-sql')"), "query editor");
  };
  const openData = async (bot) => {
    await client.send("Page.navigate", { url: `http://127.0.0.1:${port}/${bot}/database?table=items` });
    await until(() => client.evaluate("[...document.querySelectorAll('table tbody td')].some(x=>x.textContent.trim()==='old')"), "database rows");
  };
  const write = async (sql) => {
    await client.evaluate(`{const el=document.querySelector('#database-sql'); el.value=${JSON.stringify(sql)}; el.dispatchEvent(new Event('input',{bubbles:true})); el.form.requestSubmit()}`);
  };
  await client.send("Page.navigate", { url: `http://127.0.0.1:${port}/8863203143/database?fixtureEmpty=1` });
  await until(() => client.evaluate("!!document.querySelector('#database-sql')"), "query for an empty database");
  await until(() => client.evaluate("document.querySelector('.database-query input[type=checkbox]')?.checked"), "empty database tracking capability");
  await client.evaluate("document.querySelector('.database-query input[type=checkbox]').click()");
  await write("CREATE TABLE new_table (id INT)");
  await until(() => client.evaluate("document.querySelector('.explorer-list')?.textContent.includes('new_table')"), "new table after query");
  assert.ok(await client.evaluate("window.__confirmation.includes('schema change')"));
  assert.equal(await client.evaluate("JSON.parse(window.__calls.find(x=>x.path.endsWith('/query') && x.method==='POST').body).confirm_write"), true);
  await open("8863203143");
  await until(() => client.evaluate("document.querySelector('.database-query input[type=checkbox]')?.checked"), "tracking capability");
  await write("UPDATE items SET value='sensitive-fixture'");
  await until(() => client.evaluate("document.querySelector('.tracked-write [role=status]')?.textContent.includes('not confirmed')"), "pending result");
  const operation = await client.evaluate("document.querySelector('#tracked-write-id').value");
  assert.match(operation, /^[0-9a-f]{32}$/);
  assert.equal(await client.evaluate("JSON.parse(localStorage.getItem('t4panel.last-write.8863203143'))[0]"), operation);
  assert.equal(await client.evaluate("JSON.stringify(localStorage).includes('sensitive-fixture')"), false);
  await open("8863203143");
  assert.equal(await client.evaluate("document.querySelector('#tracked-write-id').value"), operation);
  await client.evaluate("[...document.querySelectorAll('.tracked-write button')].find(x=>x.textContent.includes('Check result')).click()");
  await until(() => client.evaluate("document.querySelector('.tracked-write [role=status]')?.textContent.includes('Affected rows: 1')"), "recovered result");
  await client.evaluate("window.__mode='lost'");
  await write("DELETE FROM items");
  await until(() => client.evaluate("document.querySelector('.tracked-write [role=alert]')?.textContent.includes('may have started')"), "lost response warning");
  await client.evaluate("window.__mode='old'");
  await write("DELETE FROM items");
  await until(() => client.evaluate("document.querySelector('.tracked-write [role=alert]')?.textContent.includes('does not support')"), "older agent fallback");
  assert.equal(await client.evaluate("document.querySelectorAll('[aria-label=\"Known write operations\"] option').length"), 3);
  await client.evaluate(`{const el=document.querySelector('[aria-label="Known write operations"]'); el.value=${JSON.stringify(operation)}; el.dispatchEvent(new Event('change',{bubbles:true}))}`);
  assert.equal(await client.evaluate("document.querySelector('#tracked-write-id').value"), operation);
  assert.equal(await client.evaluate("window.__calls.filter(x=>x.path.endsWith('/query') && x.method==='POST').length"), 0);
  await client.evaluate("document.querySelector('.database-query input[type=checkbox]').click()");
  await write("DELETE FROM items");
  await until(() => client.evaluate("window.__calls.some(x=>x.path.endsWith('/query') && x.method==='POST')"), "explicit untracked fallback");
  await client.evaluate("sessionStorage.setItem('fixture.trackingMode','old')");
  await open("8863203143");
  await until(() => client.evaluate("!document.querySelector('.database-query input[type=checkbox]') && document.querySelector('.database-query')?.textContent.includes('Untracked writes')"), "older agent capability fallback");
  await write("UPDATE items SET value='legacy'");
  await until(() => client.evaluate("window.__calls.some(x=>x.path.endsWith('/query') && x.method==='POST')"), "older agent write");
  assert.ok(await client.evaluate("window.__confirmation.includes('untracked')"));
  assert.equal(await client.evaluate("window.__calls.filter(x=>x.path.endsWith('/writes') && x.method==='POST').length"), 0);
  await client.evaluate("sessionStorage.setItem('fixture.trackingMode','offline')");
  await open("8863203143");
  await until(() => client.evaluate("document.querySelector('.database-query')?.textContent.includes('Could not check tracking')"), "unknown capability warning");
  await write("DELETE FROM items");
  await until(() => client.evaluate("document.querySelector('.tracked-write [role=alert]')?.textContent.includes('may have started')"), "unavailable tracked write");
  assert.equal(await client.evaluate("window.__calls.filter(x=>x.path.endsWith('/query') && x.method==='POST').length"), 0);
  await client.evaluate("document.querySelector('.database-query input[type=checkbox]').click()");
  await write("DELETE FROM items");
  await until(() => client.evaluate("window.__calls.some(x=>x.path.endsWith('/query') && x.method==='POST')"), "explicit fallback after failed capability check");
  await client.evaluate("sessionStorage.setItem('fixture.trackingMode','cellLost')");
  await openData("8863203143");
  await client.evaluate("window.__mode='cellLost'; [...document.querySelectorAll('tbody td')].find(x=>x.textContent.trim()==='old').dispatchEvent(new MouseEvent('dblclick',{bubbles:true}))");
  await until(() => client.evaluate("!!document.querySelector('.database-cell-input')"), "inline cell editor");
  await client.evaluate("{const input=document.querySelector('.database-cell-input'); input.value='lost'; input.dispatchEvent(new Event('input',{bubbles:true})); input.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))}");
  await until(() => client.evaluate("document.querySelector('.database-cell')?.textContent.includes('Check save result') || [...document.querySelectorAll('button')].some(x=>x.textContent.includes('Check save result'))"), "cell recovery control");
  const cellOperation = await client.evaluate("JSON.parse(localStorage.getItem('t4panel.last-write.8863203143'))[0]");
  assert.match(cellOperation, /^[0-9a-f]{32}$/);
  assert.equal(await client.evaluate("JSON.stringify(localStorage).includes('lost')"), false);
  await until(() => client.evaluate("document.querySelector('.database-cell-error')?.textContent.includes('before retrying')"), "lost cell response warning");
  await client.evaluate("document.querySelector('.database-cell-input').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))");
  assert.equal(await client.evaluate("window.__calls.filter(x=>x.path.endsWith('/writes/cell') && x.method==='POST').length"), 1);
  await client.evaluate("window.__mode='cellDone'; [...document.querySelectorAll('button')].find(x=>x.textContent.includes('Check save result')).click()");
  await until(() => client.evaluate("!document.querySelector('.database-cell-input')"), "cell outcome recovery");
  await open("8863203143");
  assert.equal(await client.evaluate("document.querySelector('#database-sql') && document.querySelector('#tracked-write-id').value"), cellOperation);
  await client.evaluate("sessionStorage.setItem('fixture.trackingMode','cellLost')");
  await openData("8863203143");
  await client.evaluate("[...document.querySelectorAll('tbody td')].find(x=>x.textContent.trim()==='old').dispatchEvent(new MouseEvent('dblclick',{bubbles:true}))");
  await until(() => client.evaluate("!!document.querySelector('.database-cell-input')"), "second inline cell editor");
  await client.evaluate("{const input=document.querySelector('.database-cell-input'); input.value='uncertain'; input.dispatchEvent(new Event('input',{bubbles:true})); input.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))}");
  await until(() => client.evaluate("document.querySelector('.database-cell-error')?.textContent.includes('before retrying')"), "unresolved cell warning");
  const unresolved = await client.evaluate("JSON.parse(localStorage.getItem('t4panel.last-write.8863203143'))[0]");
  await client.evaluate("[...document.querySelectorAll('button')].find(x=>x.textContent.includes('Close and refresh')).click()");
  await until(() => client.evaluate("!document.querySelector('.database-cell-input')"), "dismissed uncertain edit");
  await open("8863203143");
  assert.equal(await client.evaluate("document.querySelector('#tracked-write-id').value"), unresolved);
  await client.evaluate("sessionStorage.setItem('fixture.trackingMode','old')");
  await openData("8863203143");
  await until(() => client.evaluate("window.__calls.some(x=>x.path.endsWith('/writes') && x.method==='GET')"), "legacy tracking capability");
  await client.evaluate("[...document.querySelectorAll('tbody td')].find(x=>x.textContent.trim()==='old').dispatchEvent(new MouseEvent('dblclick',{bubbles:true}))");
  await until(() => client.evaluate("!!document.querySelector('.database-cell-input')"), "legacy cell editor");
  await client.evaluate("{const input=document.querySelector('.database-cell-input'); input.value='legacy'; input.dispatchEvent(new Event('input',{bubbles:true})); input.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))}");
  await until(() => client.evaluate("window.__calls.some(x=>x.path==='/v1/database/8863203143' && x.method==='PUT')"), "legacy cell write");
  await client.evaluate("sessionStorage.setItem('fixture.trackingMode','offline')");
  await openData("8863203143");
  await until(() => client.evaluate("window.__calls.some(x=>x.path.endsWith('/writes') && x.method==='GET')"), "unavailable cell capability");
  await client.evaluate("[...document.querySelectorAll('tbody td')].find(x=>x.textContent.trim()==='old').dispatchEvent(new MouseEvent('dblclick',{bubbles:true}))");
  await until(() => client.evaluate("!!document.querySelector('.database-cell-input')"), "offline cell editor");
  await client.evaluate("{const input=document.querySelector('.database-cell-input'); input.value='blocked'; input.dispatchEvent(new Event('input',{bubbles:true})); input.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))}");
  await until(() => client.evaluate("document.querySelector('.database-cell-error')?.textContent.includes('Write tracking is unavailable')"), "unavailable tracking blocks cell write");
  assert.equal(await client.evaluate("window.__calls.some(x=>x.path.includes('/writes/cell') || x.method==='PUT')"), false);
  await client.evaluate("sessionStorage.setItem('fixture.trackingMode','batchLost')");
  await openData("8863203143");
  await until(() => client.evaluate("window.__calls.some(x=>x.path.endsWith('/writes') && x.method==='GET')"), "batch tracking capability");
  await client.evaluate("document.querySelector('input[aria-label=\"Select row 1\"]').click()");
  await client.evaluate("document.querySelector('nav[aria-label=\"Row pagination\"] a[aria-label=\"Next page\"]').click()");
  await until(() => client.evaluate("[...document.querySelectorAll('tbody td')].some(x=>x.textContent.trim()==='second')"), "second row page");
  await client.evaluate("document.querySelector('input[aria-label=\"Select row 1\"]').click()");
  await until(() => client.evaluate("document.querySelector('.database-selection')?.textContent.includes('2 row(s) selected')"), "cross-page row selection");
  await client.evaluate("document.querySelector('.database-delete-row').click()");
  await until(() => client.evaluate("document.querySelector('.database-selection [role=alert]')?.textContent.includes('before retrying')"), "lost batch response warning");
  const batchCall = await client.evaluate("window.__calls.find(x=>x.path.endsWith('/writes/batch-delete') && x.method==='POST')");
  assert.deepEqual(JSON.parse(batchCall.body).batch.rows, [{id:'1',value:'old'}, {id:'2',value:'second'}]);
  const batchOperation = JSON.parse(batchCall.body).operationId;
  assert.equal(await client.evaluate("JSON.parse(localStorage.getItem('t4panel.last-write.8863203143'))[0]"), batchOperation);
  assert.equal(await client.evaluate("document.querySelector('.database-delete-row').disabled"), true);
  await client.evaluate("window.__mode='batchDone'; [...document.querySelectorAll('button')].find(x=>x.textContent.includes('Check delete result')).click()");
  await until(() => client.evaluate("!document.querySelector('.database-selection')"), "batch outcome recovery");
  await until(() => client.evaluate("!!document.querySelector('input[aria-label=\"Select row 1\"]')"), "refreshed rows");
  await client.evaluate("document.querySelector('input[aria-label=\"Select row 1\"]').click()");
  await until(() => client.evaluate("document.querySelector('.database-selection')?.textContent.includes('1 row(s) selected')"), "new selection");
  await client.evaluate("history.pushState(null,'','?table=other&offset=25'); window.dispatchEvent(new PopStateEvent('popstate'))");
  await until(() => client.evaluate("document.querySelector('.explorer-main h2')?.textContent === 'other'"), "other table");
  assert.equal(await client.evaluate("!!document.querySelector('.database-selection')"), false);
  await open("8863203143");
  assert.equal(await client.evaluate("document.querySelector('#tracked-write-id').value"), batchOperation);
  const openImport = async (mode) => {
    await client.evaluate(`sessionStorage.setItem('fixture.trackingMode',${JSON.stringify(mode)})`);
    await client.send("Page.navigate", { url: `http://127.0.0.1:${port}/8863203143/database?view=recovery` });
    await until(() => client.evaluate("[...document.querySelectorAll('select option')].some(x=>x.value==='items')"), "recovery table list");
    await client.evaluate("{const s=[...document.querySelectorAll('select')].find(x=>[...x.options].some(o=>o.value==='items')); s.value='items'; s.dispatchEvent(new Event('change',{bubbles:true}))}");
    await until(() => client.evaluate("[...document.querySelectorAll('button')].some(x=>x.textContent==='Import SQL')"), "import control");
    await client.evaluate("[...document.querySelectorAll('button')].find(x=>x.textContent==='Import SQL').click()");
    await client.evaluate("{const input=document.querySelector('dialog input[type=file]'), files=new DataTransfer(); files.items.add(new File(['private-import-fixture'],'fixture.sql',{type:'text/plain'})); input.files=files.files; input.dispatchEvent(new Event('change',{bubbles:true}))}");
    await until(() => client.evaluate("[...document.querySelectorAll('dialog button')].some(x=>x.textContent==='Preview' && !x.disabled)"), "import upload");
    await client.evaluate("[...document.querySelectorAll('dialog button')].find(x=>x.textContent==='Preview').click()");
    await until(() => client.evaluate("[...document.querySelectorAll('dialog button')].some(x=>x.textContent==='Import rows' && !x.disabled)"), "import preview");
  };
  await openImport('importLost');
  await client.evaluate("[...document.querySelectorAll('dialog button')].find(x=>x.textContent==='Import rows').click()");
  await until(() => client.evaluate("document.querySelector('dialog [role=status]')?.textContent.includes('before retrying')"), "lost import response");
  const importCall = await client.evaluate("window.__calls.find(x=>x.path.endsWith('/writes/table-import') && x.method==='POST')");
  const importOperation = JSON.parse(importCall.body).operationId;
  assert.match(importOperation, /^[0-9a-f]{32}$/);
  assert.equal(await client.evaluate("JSON.stringify(localStorage).includes('private-import-fixture')"), false);
  assert.equal(await client.evaluate("[...document.querySelectorAll('dialog button')].find(x=>x.textContent==='Import rows').disabled"), true);
  await client.evaluate("window.__mode='importDone'; [...document.querySelectorAll('dialog button')].find(x=>x.textContent==='Check import result').click()");
  await until(() => client.evaluate("document.querySelector('dialog [role=status]')?.textContent.includes('Inserted 1')"), "import recovery");
  await openImport('importLost');
  await client.evaluate("[...document.querySelectorAll('dialog button')].find(x=>x.textContent==='Import rows').click()");
  await until(() => client.evaluate("document.querySelector('dialog [role=status]')?.textContent.includes('before retrying')"), "second unresolved import");
  const retainedImport = await client.evaluate("JSON.parse(localStorage.getItem('t4panel.last-write.8863203143'))[0]");
  await client.evaluate("[...document.querySelectorAll('dialog button')].find(x=>x.textContent==='Close and inspect table').click()");
  assert.equal(await client.evaluate("document.querySelector('dialog').open"), false);
  await client.evaluate("[...document.querySelectorAll('button')].find(x=>x.textContent==='Import SQL').click()");
  assert.equal(await client.evaluate("document.querySelector('dialog input[type=file]').files.length"), 0);
  assert.equal(await client.evaluate("JSON.parse(localStorage.getItem('t4panel.last-write.8863203143'))[0]"), retainedImport);
  await openImport('oldImport');
  await client.evaluate("[...document.querySelectorAll('dialog button')].find(x=>x.textContent==='Import rows').click()");
  await until(() => client.evaluate("document.querySelector('dialog [role=status]')?.textContent.includes('Inserted 1')"), "older agent import");
  assert.ok(await client.evaluate("window.__confirmation.includes('cannot track')"));
  assert.equal(await client.evaluate("window.__calls.filter(x=>x.path.endsWith('/writes/table-import')).length"), 0);
  await openImport('offline');
  await client.evaluate("[...document.querySelectorAll('dialog button')].find(x=>x.textContent==='Import rows').click()");
  await until(() => client.evaluate("document.querySelector('dialog [role=status]')?.textContent.includes('tracking is unavailable')"), "unknown import capability");
  assert.equal(await client.evaluate("window.__calls.filter(x=>x.path.endsWith('/writes/table-import') || (x.path.endsWith('/table-import') && JSON.parse(x.body).apply)).length"), 0);
  await openImport('importSlow');
  await client.evaluate("[...document.querySelectorAll('dialog button')].find(x=>x.textContent==='Import rows').click()");
  await until(() => client.evaluate("!!window.__releaseImport"), "pending import");
  const slowOperation = await client.evaluate("JSON.parse(localStorage.getItem('t4panel.last-write.8863203143'))[0]");
  await client.evaluate("document.querySelector('[aria-label=\"Bot accounts\"]').click(); [...document.querySelectorAll('.account-options button')].find(x=>x.textContent.includes('8973044179')).click()");
  await until(() => client.evaluate("location.pathname.startsWith('/8973044179')"), "account switch during import");
  await client.evaluate("window.__releaseImport(); new Promise(resolve=>setTimeout(resolve,200))");
  assert.equal(await client.evaluate("document.body.textContent.includes('Inserted 1 row(s).')"), false);
  assert.equal(await client.evaluate("(localStorage.getItem('t4panel.last-write.8973044179') ?? '').includes(" + JSON.stringify(slowOperation) + ")"), false);
  await client.evaluate("sessionStorage.removeItem('fixture.trackingMode')");
  await client.evaluate("localStorage.removeItem('t4panel.last-write.8863203143')");
  await open("8863203143");
  await client.evaluate("[...document.querySelectorAll('.tracked-write button')].find(x=>x.textContent.includes('Find IDs')).click()");
  await until(() => client.evaluate("document.querySelector('.tracked-write')?.textContent.includes('Found 1 operation ID(s)')"), "zone operation discovery");
  assert.equal(await client.evaluate("document.querySelector('#tracked-write-id').value"), 'f'.repeat(32));
  await client.evaluate("[...document.querySelectorAll('.tracked-write button')].find(x=>x.textContent.includes('Check result')).click()");
  await until(() => client.evaluate("document.querySelector('.tracked-write')?.textContent.includes('Affected rows: 1')"), "discovered result recovery");
  await client.evaluate("window.__mode='invalidHistory'; [...document.querySelectorAll('.tracked-write button')].find(x=>x.textContent.includes('Find IDs')).click()");
  await until(() => client.evaluate("document.querySelector('.tracked-write')?.textContent.includes('could not be loaded')"), "invalid history rejection");
  assert.equal(await client.evaluate("document.querySelector('#tracked-write-id').value"), 'f'.repeat(32));
  await client.evaluate("window.__mode='historyOffline'; [...document.querySelectorAll('.tracked-write button')].find(x=>x.textContent.includes('Find IDs')).click()");
  await until(() => client.evaluate("[...document.querySelectorAll('.tracked-write button')].some(x=>x.textContent.includes('Find IDs') && !x.disabled)"), "offline history retry");
  await client.evaluate("window.__mode='old'; [...document.querySelectorAll('.tracked-write button')].find(x=>x.textContent.includes('Find IDs')).click()");
  await until(() => client.evaluate("document.querySelector('.tracked-write')?.textContent.includes('does not provide saved operation IDs')"), "old history fallback");
  await client.evaluate("window.__mode='slowHistory'; [...document.querySelectorAll('.tracked-write button')].find(x=>x.textContent.includes('Find IDs')).click()");
  await until(() => client.evaluate("!!window.__releaseHistory"), "pending history request");
  await client.evaluate("document.querySelector('[aria-label=\"Bot accounts\"]').click(); [...document.querySelectorAll('.account-options button')].find(x=>x.textContent.includes('8973044179')).click()");
  await until(() => client.evaluate("location.pathname.startsWith('/8973044179')"), "account switch during history request");
  await client.evaluate("window.__releaseHistory(); new Promise(resolve=>setTimeout(resolve,200))");
  assert.ok(await client.evaluate("[...document.querySelectorAll('.account-options button')].some(x=>x.textContent.includes('8863203143'))"));
  await open("8973044179");
  assert.equal(await client.evaluate("document.querySelector('#tracked-write-id').value"), "");
  await client.evaluate("sessionStorage.setItem('fixture.trackingMode','nearHistory')");
  await openData("8863203143");
  await until(() => client.evaluate("document.querySelector('.database-write-capacity')?.getAttribute('aria-label') === 'History near limit 410 / 512'"), "near-full write history");
  assert.ok(await client.evaluate("document.querySelector('.database-write-capacity').title.includes('New tracked writes stop')"));
  await client.send("Emulation.setDeviceMetricsOverride", { width: 360, height: 780, deviceScaleFactor: 1, mobile: true });
  assert.ok(await client.evaluate("{const h=document.querySelector('.explorer-main .panel-head'); h.scrollWidth <= h.clientWidth}"));
  await client.send("Emulation.clearDeviceMetricsOverride");
  await client.evaluate("window.__mode='fullHistory'; [...document.querySelectorAll('tbody td')].find(x=>x.textContent.trim()==='old').dispatchEvent(new MouseEvent('dblclick',{bubbles:true}))");
  await until(() => client.evaluate("!!document.querySelector('.database-cell-input')"), "cell editor near capacity");
  await client.evaluate("{const input=document.querySelector('.database-cell-input'); input.value='changed'; input.dispatchEvent(new Event('input',{bubbles:true})); input.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))}");
  await until(() => client.evaluate("document.querySelector('.database-write-capacity')?.getAttribute('aria-label') === 'History full 512 / 512'"), "write history refreshed after an edit");
  await client.evaluate("sessionStorage.setItem('fixture.trackingMode','slowCapacity')");
  await openData("8863203143");
  await until(() => client.evaluate("!!window.__releaseCapacity"), "pending first-bot capacity request");
  await client.evaluate("document.querySelector('[aria-label=\"Bot accounts\"]').click(); [...document.querySelectorAll('.account-options button')].find(x=>x.textContent.includes('8973044179')).click()");
  await until(() => client.evaluate("location.pathname.startsWith('/8973044179')"), "account switch during capacity request");
  await client.evaluate("history.pushState(null,'','/8973044179/database?table=items'); window.dispatchEvent(new PopStateEvent('popstate'))");
  await until(() => client.evaluate("document.querySelector('.database-write-capacity')?.getAttribute('aria-label') === 'History 1 / 512'"), "second-bot capacity");
  await client.evaluate("window.__releaseCapacity(); new Promise(resolve=>setTimeout(resolve,200))");
  assert.ok(await client.evaluate("document.querySelector('.database-write-capacity')?.getAttribute('aria-label') === 'History 1 / 512'"));
  console.log("tracked SQL UI: recovery, lost responses, older zones and bot isolation passed");
} finally {
  client?.socket.close();
  await cleanupBrowser(chrome, server, profile);
}
