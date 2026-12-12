// Exercise the built workspace in a real, network-isolated Chromium fixture.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, readFile } from "node:fs/promises";
import http from "node:http";
import { tmpdir } from "node:os";
import { extname, join } from "node:path";
import { cleanupBrowser } from "./browser-test-cleanup.mjs";

const dist = join(process.cwd(), "web/dist");
const profile = await mkdtemp(join(tmpdir(), "t4panel-history-browser-"));
const server = http.createServer(async (request, response) => {
  const path = new URL(request.url, "http://127.0.0.1").pathname;
  const name = path.startsWith("/assets/") && !path.includes("..") ? path.slice(1) : "index.html";
  const type = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css" }[extname(name)] ?? "application/octet-stream";
  try { response.writeHead(200, { "Content-Type": type }); response.end(await readFile(join(dist, name))); }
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
    const message = JSON.parse(event.data);
    const task = pending.get(message.id);
    if (!task) return;
    pending.delete(message.id);
    if (message.error) task.reject(new Error(message.error.message)); else task.resolve(message.result);
  });
  function send(method, params = {}) {
    const id = ++sequence;
    return new Promise((resolve, reject) => {
      pending.set(id, { resolve, reject });
      socket.send(JSON.stringify({ id, method, params }));
    });
  }
  async function evaluate(expression) {
    const result = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.text);
    return result.result.value;
  }
  return { socket, send, evaluate };
}

const setup = `
  const realNow=Date.now.bind(Date); window.__timeOffset=0; Date.now=()=>realNow()+window.__timeOffset;
  const expiryFixture = sessionStorage.getItem('t4panel-test-expiry') === '1';
  const relocationFixture = sessionStorage.getItem('t4panel-test-relocation');
  const relocationNow = Math.floor(Date.now()/1000), relocationDeadline = relocationNow + 28800;
  const relocationToken = (zone, epoch) => 'zone2:8863203143:' + zone + ':' + epoch + ':' +
    (relocationNow + 1800) + ':' + relocationDeadline + '.' + 'a'.repeat(64);
  const fixtureSession = (botId) => ({botId, zoneId:'pizza', zoneEndpoint:'https://zone.invalid',
    accessToken:relocationFixture && botId==='8863203143' ? relocationToken('pizza',5) : 'fixture',
    expiresAt:relocationFixture ? (relocationNow+1800)*1000 : Date.now()+(expiryFixture ? 60000 : 3600000)});
  sessionStorage.setItem('t4panel.zone-sessions', JSON.stringify({
    accounts:expiryFixture?[fixtureSession('8863203143')]:[fixtureSession('8863203143'), fixtureSession('12345')], activeBot:'8863203143'}));
  window.__mode=relocationFixture === 'read' ? 'moved-read' : 'ready'; window.__calls=[]; window.__fileWrites=0;
  window.__sourceWrites=0; window.__targetWrites=0; window.__relocationCalls=0;
  window.__confirmResult=false; window.__confirmCalls=0;
  window.confirm=()=>{ window.__confirmCalls++; return window.__confirmResult; };
  const realInterval=window.setInterval.bind(window);
  window.setInterval=(callback, delay, ...args)=>{ if(delay===30000) window.__refreshTick=callback; return realInterval(callback,delay,...args); };
  const normalFetch = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const url = new URL(typeof input === 'string' ? input : input.url, location.href);
    if (relocationFixture && url.hostname === 't4panel-api.mehrnet.com' && url.pathname === '/v1/session/relocate') {
      window.__relocationCalls++;
      await new Promise(resolve => setTimeout(resolve,20));
      return Response.json({botId:'8863203143',zoneId:'pasta',zoneEndpoint:'https://zone-next.invalid',
        accessToken:relocationToken('pasta',7),expiresAt:(relocationNow+1800)*1000});
    }
    if (!['zone.invalid','zone-next.invalid'].includes(url.hostname)) return normalFetch(input, init);
    window.__calls.push(url.pathname + url.search);
    if (relocationFixture && url.hostname === 'zone.invalid' && window.__mode === 'moved-read') return new Response('{}', {status:401});
    if (relocationFixture && init?.method === 'PUT' && url.pathname.includes('/v1/files/')) {
      if (url.hostname === 'zone.invalid') { window.__sourceWrites++; return new Response('{}', {status:401}); }
      window.__targetWrites++; return Response.json({ok:true});
    }
    if (url.pathname === '/v1/session/refresh') {
      if (window.__mode === 'revoke-refresh-race') return Response.json({accessToken:'refreshed',expiresAt:Date.now()+3600000});
      return new Response('{}', {status:window.__mode === 'expired' ? 401 : 503});
    }
    if (url.pathname === '/v1/session/revoke') {
      if (window.__mode === 'revoke-unsupported') return new Response('{}', {status:501});
      if (window.__mode === 'revoke-unknown') return new Response('{}', {status:503});
      if (window.__mode === 'revoke-refresh-race') await new Promise(resolve => { window.__releaseRevoke=resolve; });
      return Response.json({ok:true});
    }
    if (url.pathname.endsWith('/runtime')) {
      if (window.__mode === 'expired') return new Response('{}', {status:401});
      if (window.__mode === 'malformed-health') return Response.json({lifecycle:null});
      const webhook=window.__mode === 'webhook-new'
        ? {health:'unknown',urlState:'matching',pendingUpdates:3,observedAt:100} : {health:'unknown'};
      return Response.json({...(window.__mode === 'wrong-health-bot' ? {botId:'12345'} : {}),
        ...(window.__mode === 'legacy-no-lifecycle' ? {} : {lifecycle:{state:'unknown',canChange:false}}),
        php:{health:'unknown'},
        webhook,scheduler:{health:'unknown'},logs:{phpErrorTail:null,
          ...(window.__mode === 'webhook-new' ? {cronTail:'scheduled <img src=x onerror=alert(1)>'} : {})}});
    }
    if (url.pathname.endsWith('/updates/status')) {
      const botId=url.pathname.split('/')[3];
      const worker=window.__mode === 'webhook-new'
        ? {state:'idle',updatedAt:100,lastSuccessMs:37,lastSuccessAt:99} : {state:'idle',updatedAt:100};
      return Response.json({botId,inbox:{total:0,queued:0,leased:0,uncertain:0},worker});
    }
    const parts = url.pathname.split('/');
    if (parts.length === 5 && parts[1] === 'v1' && parts[2] === 'files' && parts[4] === 'config.php') {
      if (init?.method === 'PUT') { window.__fileWrites++; return new Response('', {status:423}); }
      return Response.json({path:'config.php',text:'before',editable:true});
    }
    if (parts.length === 4 && parts[1] === 'v1' && parts[2] === 'files') {
      if (init?.method === 'POST') return new Response('', {status:423});
      return Response.json({entries:[{path:'config.php',bytes:6}],writable:true});
    }
    if (url.pathname.includes('/v1/git/')) {
      const botId=url.pathname.split('/')[3], hash='a'.repeat(40);
      if (window.__mode === 'no_head') return Response.json({botId,state:'no_head',commits:[],nextCursor:null,truncated:false});
      if (window.__mode === 'not_repository') return Response.json(url.pathname.endsWith('/changes')
        ? {botId,state:'not_repository',changes:[],truncated:false}
        : {botId,state:'not_repository',commits:[],nextCursor:null,truncated:false});
      if (window.__mode === 'old') return new Response('{}', {status:404});
      if (window.__mode === 'old-unauthorized') return new Response('{}', {status:401});
      if (url.pathname.endsWith('/preview')) {
        const selection=JSON.parse(init.body);
        const state=window.__mode === 'preview-large' ? 'too_large' : window.__mode === 'preview-binary' ? 'binary' : 'ready';
        return Response.json({botId,...selection,state,content:state === 'ready' ? btoa('historic <img src=x onerror=alert(1)>') : null});
      }
      if (url.pathname.endsWith('/changes')) return Response.json({botId,state:'ready',truncated:false,
        changes:[{path:'<img src=x onerror=alert(1)>',index:' ',worktree:'M'},
                 {path:'new.txt',index:'?',worktree:'?'}]});
      if (window.__mode === 'slow') {
        window.__pending=true;
        await new Promise((_, reject) => init.signal.addEventListener('abort', () => {
          window.__aborted=true; reject(new DOMException('Aborted', 'AbortError'));
        }, {once:true}));
      }
      if (window.__mode === 'long') return Response.json({botId,state:'ready',nextCursor:null,truncated:false,
        commits:Array.from({length:50},(_,i)=>({id:hash,committedAt:1,author:'Fixture',subject:'Commit '+i}))});
      const more=url.searchParams.has('cursor');
      const commits=more?[{id:hash,committedAt:1,author:'Fixture',subject:'Second commit'}]
        :Array.from({length:50},(_,i)=>({id:hash,committedAt:1,author:'Fixture',
          subject:i===0?'<img src=x onerror=alert(1)>':'Fixture '+i}));
      return Response.json({botId,state:'ready',commits,
        nextCursor:more?null:hash+':50',truncated:false});
    }
    return Response.json({entries:[],writable:false});
  };
`;

let client;
try {
  client = await connect();
  await client.send("Page.enable");
  await client.send("Page.addScriptToEvaluateOnNewDocument", { source: setup });
  await client.send("Page.navigate", { url: `http://127.0.0.1:${port}/8863203143/filemanager` });
  await until(() => client.evaluate("!!document.querySelector('[aria-label=\"Git history\"]')"), "history button");
  await client.evaluate("document.querySelector('[aria-label=\"Git history\"]').click()");
  await until(() => client.evaluate("document.querySelector('.git-history-list strong')?.textContent"), "first commit");
  assert.ok(await client.evaluate("document.querySelector('.git-preview-button').disabled"), "preview requires a selected file");
  assert.equal(await client.evaluate("document.querySelector('.git-history-list strong').textContent"), "<img src=x onerror=alert(1)>");
  assert.equal(await client.evaluate("document.querySelector('.git-history-list strong').children.length"), 0);
  await client.evaluate("[...document.querySelectorAll('dialog button')].find(x => x.textContent === 'Load more').click()");
  await until(() => client.evaluate("document.querySelectorAll('.git-history-list strong').length === 51"), "next history page");
  assert.equal(await client.evaluate("document.querySelectorAll('.git-history-list strong')[50].textContent"), "Second commit");
  assert.equal(await client.evaluate("window.__calls.filter(x => x.includes('/v1/git/')).length"), 2);
  await client.evaluate("[...document.querySelectorAll('dialog button')].find(x => x.textContent === 'Changes').click()");
  await until(() => client.evaluate("document.querySelector('.git-changes-list strong')?.textContent"), "working-tree changes");
  assert.equal(await client.evaluate("document.querySelector('.git-changes-list strong').textContent"), "<img src=x onerror=alert(1)>");
  assert.equal(await client.evaluate("document.querySelector('.git-changes-list strong').children.length"), 0);
  assert.ok(await client.evaluate("document.querySelector('.git-changes-list').textContent.includes('Untracked')"));
  await client.evaluate("document.querySelector('[aria-label=\"Refresh changes\"]').click()");
  await until(() => client.evaluate("window.__calls.filter(x => x.endsWith('/changes')).length === 2"), "changes refresh");
  await client.evaluate("[...document.querySelectorAll('dialog button')].find(x => x.textContent === 'History').click()");
  assert.equal(await client.evaluate("document.querySelectorAll('.git-history-list strong').length"), 51);
  await client.evaluate("document.querySelector('dialog [aria-label=\"Close\"]').click(); window.__mode='no_head'");
  await client.evaluate("document.querySelector('[aria-label=\"Git history\"]').click()");
  await until(() => client.evaluate("document.querySelector('dialog')?.textContent.includes('No HEAD commit')"), "unborn HEAD state");
  await client.evaluate("document.querySelector('dialog [aria-label=\"Close\"]').click(); window.__mode='not_repository'");
  await client.evaluate("document.querySelector('[aria-label=\"Git history\"]').click()");
  await until(() => client.evaluate("document.querySelector('dialog')?.textContent.includes('does not have a Git repository')"), "missing repository state");
  await client.evaluate("[...document.querySelectorAll('dialog button')].find(x => x.textContent === 'Changes').click()");
  await until(() => client.evaluate("document.querySelector('dialog')?.textContent.includes('does not have a Git repository')"), "missing repository changes state");
  await client.evaluate("document.querySelector('dialog [aria-label=\"Close\"]').click(); window.__mode='old'");
  await client.evaluate("document.querySelector('[aria-label=\"Git history\"]').click()");
  await until(() => client.evaluate("document.querySelector('dialog')?.textContent.includes('unavailable on this zone')"), "older agent fallback");
  await client.evaluate("document.querySelector('dialog [aria-label=\"Close\"]').click(); window.__mode='slow'");
  await client.evaluate("document.querySelector('[aria-label=\"Git history\"]').click()");
  await until(() => client.evaluate("window.__pending"), "pending request");
  await client.evaluate("document.querySelector('dialog [aria-label=\"Close\"]').click()");
  await until(() => client.evaluate("window.__aborted"), "closed-dialog cancellation");
  await client.send("Page.navigate", { url: `http://127.0.0.1:${port}/12345/filemanager` });
  await until(() => client.evaluate("!!document.querySelector('.explorer') && location.pathname.startsWith('/12345/')"), "non-pilot workspace");
  await until(() => client.evaluate("!!document.querySelector('[aria-label=\"Git history\"]')"), "non-pilot history button");
  await client.evaluate("window.__mode='old-unauthorized'; document.querySelector('[aria-label=\"Git history\"]').click()");
  await until(() => client.evaluate("document.querySelector('dialog')?.textContent.includes('unavailable on this zone')"), "non-pilot older agent fallback");
  assert.ok(await client.evaluate("window.__calls.some(x => x.includes('/v1/git/12345/history'))"));
  assert.ok(await client.evaluate("location.pathname.startsWith('/12345/')"), "older agent must not sign out a valid account");
  await client.evaluate("[...document.querySelectorAll('dialog button')].find(x => x.textContent === 'Changes').click()");
  await until(() => client.evaluate("document.querySelector('dialog')?.textContent.includes('Git changes are unavailable')"), "older agent changes fallback");
  assert.ok(await client.evaluate("location.pathname.startsWith('/12345/')"));
  await client.evaluate("document.querySelector('dialog [aria-label=\"Close\"]').click()");
  await client.send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await client.send("Page.navigate", { url: `http://127.0.0.1:${port}/8863203143/filemanager` });
  await until(() => client.evaluate("!!document.querySelector('[aria-label=\"Git history\"]')"), "mobile history button");
  await client.evaluate("window.__mode='long'; document.querySelector('[aria-label=\"Git history\"]').click()");
  await until(() => client.evaluate("document.querySelectorAll('.git-history-list strong').length === 50"), "mobile history");
  assert.ok(await client.evaluate("document.querySelector('dialog').getBoundingClientRect().width <= innerWidth - 10"));
  const top = await client.evaluate("document.querySelector('.git-history-dialog header').getBoundingClientRect().top");
  await client.evaluate("document.querySelector('dialog').scrollTop = 500");
  const scrolledTop = await client.evaluate("document.querySelector('.git-history-dialog header').getBoundingClientRect().top");
  assert.ok(Math.abs(top - scrolledTop) < 2, "history header stays visible while scrolling");
  await client.send("Page.navigate", { url: `http://127.0.0.1:${port}/8863203143` });
  await until(() => client.evaluate("document.body.textContent.includes('Webhook delivery')"), "old webhook status");
  assert.equal(await client.evaluate("document.body.textContent.includes('Local webhook URL')"), false);
  assert.equal(await client.evaluate("document.body.textContent.includes('Recent scheduled output')"), false);
  assert.ok(await client.evaluate("document.body.textContent.includes('Last update processingNot observed')"));
  await client.evaluate("window.__mode='webhook-new'; [...document.querySelectorAll('button')].find(x => x.textContent === 'Refresh').click()");
  await until(() => client.evaluate("document.body.textContent.includes('Local pending updates')"), "webhook observation");
  await until(() => client.evaluate("document.body.textContent.includes('Last update processing37 ms')"), "update timing");
  await until(() => client.evaluate("document.body.textContent.includes('scheduled <img src=x onerror=alert(1)>')"), "scheduled output");
  assert.equal(await client.evaluate("[...document.querySelectorAll('pre')].find(x => x.textContent.includes('scheduled <img'))?.children.length"), 0);
  const observation = await client.evaluate("[...document.querySelectorAll('dl.placement div')].map(x => x.textContent)");
  assert.ok(observation.includes('Webhook deliveryunknown'));
  assert.ok(observation.includes('Local webhook URLmatching'));
  assert.ok(observation.includes('Local pending updates3'));
  for (const mode of ['malformed-health', 'wrong-health-bot']) {
    await client.evaluate(`window.__mode='${mode}'; [...document.querySelectorAll('button')].find(x => x.textContent === 'Refresh').click()`);
    await until(() => client.evaluate("document.body.textContent.includes('Bot health is unavailable.')"), mode);
    assert.equal(await client.evaluate("document.body.textContent.includes('Start bot')"), false);
  }
  await client.evaluate("window.__mode='legacy-no-lifecycle'; [...document.querySelectorAll('button')].find(x => x.textContent === 'Refresh').click()");
  await until(() => client.evaluate("[...document.querySelectorAll('dl.placement div')].some(x => x.textContent === 'Runtime stateunknown')"), "legacy runtime report");
  assert.equal(await client.evaluate("document.body.textContent.includes('Start bot')"), false);
  await client.send("Page.navigate", { url: `http://127.0.0.1:${port}/8863203143/filemanager?path=config.php` });
  await until(() => client.evaluate("!!document.querySelector('.cm-content[contenteditable=true]')"), "file editor");
  await client.evaluate("window.__mode='ready'; document.querySelector('[aria-label=\"Git history\"]').click()");
  await until(() => client.evaluate("!!document.querySelector('.git-preview-button:not(:disabled)')"), "file history preview action");
  await client.evaluate("document.querySelector('.git-preview-button').click()");
  await until(() => client.evaluate("!!document.querySelector('.git-preview-content')"), "file history preview");
  assert.equal(await client.evaluate("document.querySelector('.git-preview-content').textContent"), "historic <img src=x onerror=alert(1)>");
  assert.equal(await client.evaluate("document.querySelector('.git-preview-content').children.length"), 0);
  await client.evaluate("[...document.querySelectorAll('dialog button')].find(x => x.textContent === 'Load into editor').click()");
  await until(() => client.evaluate("document.querySelector('.cm-content')?.textContent.includes('historic <img')"), "historical text loaded into editor");
  assert.equal(await client.evaluate("window.__fileWrites"), 0, "loading a historical file must not write it");
  assert.equal(await client.evaluate("document.querySelector('.file-editor button[type=submit]').disabled"), false);
  await client.evaluate("document.querySelector('.cm-content').focus()");
  await client.send("Input.dispatchKeyEvent", {type:"rawKeyDown",key:"z",code:"KeyZ",windowsVirtualKeyCode:90,nativeVirtualKeyCode:90,modifiers:2});
  await client.send("Input.dispatchKeyEvent", {type:"keyUp",key:"z",code:"KeyZ",windowsVirtualKeyCode:90,nativeVirtualKeyCode:90,modifiers:2});
  await until(() => client.evaluate("document.querySelector('.cm-content')?.textContent === 'before'"), "undo historical replacement");
  assert.equal(await client.evaluate("document.querySelector('.file-editor button[type=submit]').disabled"), true);
  await client.evaluate("document.querySelector('[aria-label=\"Git history\"]').click()");
  await until(() => client.evaluate("!!document.querySelector('.git-preview-button:not(:disabled)')"), "reopened file history");
  await client.evaluate("document.querySelector('.git-preview-button').click()");
  await until(() => client.evaluate("!!document.querySelector('.git-preview-content')"), "reopened historical preview");
  for (const [mode, text] of [['preview-large', '64 KiB'], ['preview-binary', 'Binary files']]) {
    await client.evaluate(`window.__mode='${mode}'; [...document.querySelectorAll('dialog button')].find(x => x.textContent === 'Back to history').click(); document.querySelector('.git-preview-button').click()`);
    await until(() => client.evaluate(`document.querySelector('dialog')?.textContent.includes('${text}')`), mode);
  }
  await client.evaluate("document.querySelector('dialog [aria-label=\"Close\"]').click(); window.__mode='ready'");
  await client.evaluate("document.querySelector('.cm-content').focus()");
  await client.send("Input.insertText", { text: " changed" });
  await until(() => client.evaluate("!document.querySelector('.file-editor button[type=submit]').disabled"), "unsaved file edit");
  await client.evaluate("document.querySelector('[aria-label=\"Git history\"]').click()");
  await until(() => client.evaluate("!!document.querySelector('.git-preview-button:not(:disabled)')"), "dirty file history");
  await client.evaluate("document.querySelector('.git-preview-button').click()");
  await until(() => client.evaluate("!!document.querySelector('.git-preview-content')"), "dirty file preview");
  assert.equal(await client.evaluate("[...document.querySelectorAll('dialog button')].find(x => x.textContent === 'Load into editor').disabled"), true);
  assert.ok(await client.evaluate("document.querySelector('.cm-content').textContent.includes('changed')"));
  assert.equal(await client.evaluate("window.__fileWrites"), 0);
  await client.evaluate("document.querySelector('dialog [aria-label=\"Close\"]').click()");
  await client.evaluate("history.replaceState(null,'',location.pathname); history.pushState(null,'',location.pathname+'?path=config.php'); history.back()");
  await until(() => client.evaluate("window.__confirmCalls === 1"), "blocked browser back");
  assert.ok(await client.evaluate("location.search.includes('path=config.php') && document.querySelector('.cm-content').textContent.includes('changed')"));
  assert.ok(await client.evaluate("!window.dispatchEvent(new Event('beforeunload', {cancelable:true}))"), "dirty editor must guard reload");
  await client.evaluate("document.querySelector('.desktop-nav a[href$=\"/database\"]').click()");
  assert.equal(await client.evaluate("window.__confirmCalls"), 2);
  assert.ok(await client.evaluate("location.search.includes('path=config.php')"));
  await client.evaluate("document.querySelector('[aria-label=\"Bot accounts\"]').click(); [...document.querySelectorAll('.account-options button')].find(x => x.textContent.includes('12345')).click()");
  assert.equal(await client.evaluate("window.__confirmCalls"), 3);
  assert.ok(await client.evaluate("location.pathname.startsWith('/8863203143/')"));
  await client.evaluate("document.querySelector('.file-editor button[type=submit]').click()");
  await until(() => client.evaluate("document.querySelector('.file-editor [role=alert]')?.textContent.includes('Another file operation')"), "busy save message");
  assert.ok(await client.evaluate("document.querySelector('.cm-content').textContent.includes('changed')"));
  await client.evaluate("document.querySelector('[aria-label=\"File actions\"]').click()");
  await client.evaluate("const input=document.querySelector('.file-action-form input[required]'); input.value='new.txt'; input.dispatchEvent(new Event('input',{bubbles:true})); document.querySelector('.file-action-form').requestSubmit()");
  await until(() => client.evaluate("document.querySelector('.file-action-message')?.textContent.includes('Another file operation')"), "busy file action message");
  await client.evaluate("document.querySelector('.file-action-dialog[open] [aria-label=\"Close file actions\"]').click(); window.__confirmResult=true; document.querySelector('.desktop-nav a[href$=\"/database\"]').click()");
  await until(() => client.evaluate("location.pathname.endsWith('/database')"), "confirmed navigation");
  assert.equal(await client.evaluate("window.__confirmCalls"), 4, "approved navigation should prompt once");
  await client.evaluate("document.querySelector('.desktop-nav a[href$=\"/filemanager\"]').click()");
  await until(() => client.evaluate("location.pathname.endsWith('/filemanager') && !location.search"), "clean navigation");
  assert.equal(await client.evaluate("window.__confirmCalls"), 4, "clean navigation must not prompt");
  for (const [mode, text] of [['revoke-unsupported', 'unavailable on this zone'],
                              ['revoke-unknown', 'may have completed']]) {
    await client.evaluate(`window.__mode='${mode}'; document.querySelector('[aria-label="Bot accounts"]').click();
      [...document.querySelectorAll('.account-options button')].find(x => x.textContent === 'Sign out all sessions').click()`);
    await until(() => client.evaluate(`document.body.textContent.includes('${text}')`), mode);
    assert.ok(await client.evaluate("location.pathname.startsWith('/8863203143/')"));
    await client.evaluate("[...document.querySelectorAll('.session-expired-notice button')].find(x => x.textContent === 'Dismiss').click()");
  }
  await client.evaluate(`window.__mode='ready'; document.querySelector('[aria-label="Bot accounts"]').click();
    [...document.querySelectorAll('.account-options button')].find(x => x.textContent === 'Sign out all sessions').click()`);
  await until(() => client.evaluate("location.pathname.split('/')[1] === '12345'"), "successful bot session revocation");
  assert.ok(await client.evaluate("document.body.textContent.includes('All sessions were signed out')"));
  assert.deepEqual(await client.evaluate("JSON.parse(sessionStorage.getItem('t4panel.zone-sessions')).accounts.map(x => x.botId)"), ['12345']);
  await client.send("Page.navigate", { url: `http://127.0.0.1:${port}/8863203143/filemanager?path=config.php` });
  await until(() => client.evaluate("!!document.querySelector('.cm-content[contenteditable=true]')"), "revocation fixture editor");
  await client.evaluate("document.querySelector('.cm-content').focus()");
  await client.send("Input.insertText", { text: " unsaved" });
  await until(() => client.evaluate("!document.querySelector('.file-editor button[type=submit]').disabled"), "revocation fixture edit");
  await client.evaluate(`window.__confirmResult=false; document.querySelector('[aria-label="Bot accounts"]').click();
    [...document.querySelectorAll('.account-options button')].find(x => x.textContent === 'Sign out all sessions').click()`);
  assert.equal(await client.evaluate("window.__calls.filter(x => x === '/v1/session/revoke').length"), 0);
  await client.evaluate(`window.__confirmResult=true; document.querySelector('[aria-label="Bot accounts"]').click();
    [...document.querySelectorAll('.account-options button')].find(x => x.textContent === 'Sign out all sessions').click()`);
  await until(() => client.evaluate("document.body.textContent.includes('All sessions were signed out')"), "revocation with unsaved edits");
  assert.ok(await client.evaluate("document.querySelector('.cm-content').textContent.includes('unsaved')"));
  assert.ok(await client.evaluate("document.body.textContent.includes('This session expired')"));
  await client.evaluate("[...document.querySelectorAll('.session-expired-notice button')].find(x => x.textContent === 'sign in again').click()");
  await until(() => client.evaluate("location.pathname.split('/')[1] === '12345'"), "leave revoked session after preserving edits");
  await client.evaluate("sessionStorage.setItem('t4panel-test-expiry','1')");
  await client.send("Page.navigate", { url: `http://127.0.0.1:${port}/8863203143/filemanager?path=config.php` });
  await until(() => client.evaluate("!!document.querySelector('.cm-content[contenteditable=true]') && !!window.__refreshTick"), "expiry fixture editor");
  await client.evaluate("document.querySelector('.cm-content').focus()");
  await client.send("Input.insertText", { text: " unsaved" });
  await until(() => client.evaluate("!document.querySelector('.file-editor button[type=submit]').disabled"), "expiry fixture edit");
  await client.evaluate("window.__mode='expired'; window.__refreshTick()");
  await until(() => client.evaluate("document.querySelector('.session-expired-notice')?.textContent.includes('session expired')"), "session-expiry warning");
  assert.ok(await client.evaluate("document.querySelector('.cm-content').textContent.includes('unsaved')"));
  await client.evaluate("document.querySelector('.session-expired-notice button').click()");
  assert.ok(await client.evaluate("document.querySelector('.cm-content').textContent.includes('unsaved')"), "cancelled sign-in preserves edits");
  await client.evaluate("window.__confirmResult=true; document.querySelector('.session-expired-notice button').click()");
  await until(() => client.evaluate("document.querySelector('h1')?.textContent === 'Sign in'"), "sign in after expiry");
  await client.evaluate("sessionStorage.removeItem('t4panel-test-expiry'); sessionStorage.setItem('t4panel-test-relocation','read')");
  await client.send("Page.navigate", { url: `http://127.0.0.1:${port}/8863203143/filemanager?path=config.php` });
  await until(() => client.evaluate("!!document.querySelector('.cm-content[contenteditable=true]')"), "relocated file read");
  assert.equal(await client.evaluate("JSON.parse(sessionStorage.getItem('t4panel.zone-sessions')).accounts.find(x => x.botId === '8863203143').zoneId"), 'pasta');
  assert.ok(await client.evaluate("window.__relocationCalls >= 1"));
  await client.evaluate("sessionStorage.setItem('t4panel-test-relocation','write')");
  await client.send("Page.navigate", { url: `http://127.0.0.1:${port}/8863203143/filemanager?path=config.php` });
  await until(() => client.evaluate("!!document.querySelector('.cm-content[contenteditable=true]')"), "relocation edit fixture");
  await client.evaluate("document.querySelector('.cm-content').focus()");
  await client.send("Input.insertText", { text: " user edit" });
  await until(() => client.evaluate("!document.querySelector('.file-editor button[type=submit]').disabled"), "relocation unsaved edit");
  await client.evaluate("document.querySelector('.file-editor button[type=submit]').click()");
  await until(() => client.evaluate("document.querySelector('.file-editor')?.textContent.includes('Your bot moved to another zone')"), "relocated save notice");
  assert.equal(await client.evaluate("window.__sourceWrites"), 1);
  assert.equal(await client.evaluate("window.__targetWrites"), 0);
  assert.ok(await client.evaluate("document.querySelector('.cm-content').textContent.includes('user edit')"));
  await client.evaluate("document.querySelector('.file-editor button[type=submit]').click()");
  await until(() => client.evaluate("window.__targetWrites === 1 && document.querySelector('.file-editor button[type=submit]').disabled"), "explicit save on target");
  assert.equal(await client.evaluate("window.__sourceWrites"), 1);
  await client.evaluate("sessionStorage.removeItem('t4panel-test-relocation')");
  await client.send("Page.navigate", { url: `http://127.0.0.1:${port}/8863203143/filemanager?path=config.php` });
  await until(() => client.evaluate("!!document.querySelector('.cm-content[contenteditable=true]') && !!window.__refreshTick"), "revocation race fixture");
  await client.evaluate(`window.__mode='revoke-refresh-race'; window.__confirmResult=true;
    document.querySelector('[aria-label="Bot accounts"]').click();
    [...document.querySelectorAll('.account-options button')].find(x => x.textContent === 'Sign out all sessions').click()`);
  await until(() => client.evaluate("typeof window.__releaseRevoke === 'function'"), "pending session revocation");
  await client.evaluate("window.__timeOffset=56*60*1000; window.__refreshTick()");
  await until(() => client.evaluate("JSON.parse(sessionStorage.getItem('t4panel.zone-sessions')).accounts.find(x => x.botId === '8863203143').accessToken === 'refreshed'"), "concurrent session refresh");
  await client.evaluate("window.__releaseRevoke()");
  await until(() => client.evaluate("location.pathname.split('/')[1] === '12345'"), "sign out the refreshed session after revocation");
  assert.deepEqual(await client.evaluate("JSON.parse(sessionStorage.getItem('t4panel.zone-sessions')).accounts.map(x => x.botId)"), ['12345']);
  console.log("browser history dialog, pagination, escaping, pilot scope and mobile scrolling passed");
} finally {
  client?.socket.close();
  await cleanupBrowser(chrome, server, profile);
}
