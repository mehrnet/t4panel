const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const ts = require('typescript');

// Compile the real browser session module to a disposable CommonJS fixture.
const fixture = fs.mkdtempSync(path.join(__dirname, '../../node_modules/.session-test-'));
for (const name of ['api', 'http', 'session-transport', 'table-search', 'database-write', 'update-control-api', 'git-history-api']) {
  let source = fs.readFileSync(path.join(__dirname, '../src', name + '.ts'), 'utf8');
  source = source.replace('from "./http"', 'from "./http.cjs"');
  source = source.replace('from "./api"', 'from "./api.cjs"');
  source = source.replace('from "./session-transport"', 'from "./session-transport.cjs"');
  const output = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
  fs.writeFileSync(path.join(fixture, name + '.cjs'), output);
}
test('database write errors distinguish unknown outcomes from rejection', () => {
  const { writeOutcomeUnknown, writeOutcomeWarning } = require(path.join(fixture, 'database-write.cjs'));
  for (const status of [0, 408, 500, 502, 503, 504]) assert.equal(writeOutcomeUnknown(status), true);
  for (const status of [400, 401, 403, 409, 412, 413, 422]) assert.equal(writeOutcomeUnknown(status), false);
  assert.match(writeOutcomeWarning, /may have completed.*before retrying/i);
});
const stored = JSON.stringify({ accounts: [
  { botId: '12345', zoneId: 'test', zoneEndpoint: 'https://synthetic.invalid', accessToken: 'old', expiresAt: Date.now() + 60000 },
  { botId: '67890', zoneId: 'test', zoneEndpoint: 'https://synthetic.invalid', accessToken: 'other', expiresAt: Date.now() + 3600000 },
], activeBot: '12345' });
global.sessionStorage = { getItem: () => stored, setItem: () => {} };
global.location = { pathname: '/' };
const api = require(path.join(fixture, 'api.cjs'));

test('management requests share refresh and cannot save to a newly selected account', async () => {
  const calls = [];
  global.fetch = async (url, init) => {
    calls.push({ url, authorization: init.headers.Authorization });
    if (url.endsWith('/v1/session/refresh')) {
      await new Promise(resolve => setTimeout(resolve, 10));
      return Response.json({ accessToken: 'fresh', expiresAt: Date.now() + 3600000 });
    }
    return Response.json({ ok: true });
  };
  const [file, cell] = await Promise.all([
    api.fileAction('12345', { action: 'mkdir', path: 'fixture' }),
    api.saveDatabaseCell('12345', { table: 'test', column: 'v', key: '1', expected: 'a', value: 'b' }),
  ]);
  assert.ok(file.ok && cell.ok);
  assert.equal(calls.filter(call => call.url.endsWith('/v1/session/refresh')).length, 1);
  assert.deepEqual(calls.slice(1).map(call => call.authorization), ['Bearer fresh', 'Bearer fresh']);
  api.currentSession().expiresAt = Date.now() + 60000;
  let release;
  global.fetch = async url => {
    calls.push({ url });
    await new Promise(resolve => { release = resolve; });
    return Response.json({ accessToken: 'fresh-again', expiresAt: Date.now() + 3600000 });
  };
  const saving = api.saveSnapshotFile('12345', 'config.php', 'old', 'new');
  for (let i = 0; !release && i < 100; i++) await new Promise(resolve => setTimeout(resolve, 1));
  assert.ok(release, 'refresh must start');
  api.selectAccount('67890');
  release();
  assert.deepEqual(await saving, { ok: false, status: 0 });
  assert.equal(calls.filter(call => call.url.includes('/v1/files/12345/')).length, 0);
  api.currentSession().expiresAt = Date.now() + 60000;
  global.fetch = async () => { throw new Error('network down'); };
  const fallback = await api.freshSession('67890');
  assert.ok(fallback.ok);
  assert.equal(fallback.data.accessToken, 'other');
  global.fetch = async () => new Response('{}', { status: 401 });
  assert.deepEqual(await api.freshSession('67890'), { ok: false, status: 401, error: undefined });
});
test('table search falls back safely when an older agent rejects search', async () => {
  api.currentSession().expiresAt = Date.now() + 3600000;
  const { readTablePage } = require(path.join(fixture, 'table-search.cjs'));
  const calls = [];
  global.fetch = async url => {
    calls.push(String(url));
    if (new URL(url).searchParams.has('q')) return new Response('{}', { status: 400 });
    return Response.json({ tables: ['alpha'], total: 1, nextOffset: null });
  };
  const result = await readTablePage('limit=25&offset=0&q=alpha', new AbortController().signal);
  assert.ok(result.ok);
  assert.equal(result.data.searchScope, 'page');
  assert.equal(calls.length, 2);
  assert.equal(new URL(calls[1]).searchParams.has('q'), false);
  global.fetch = async () => Response.json({ tables: ['alpha'], total: 1, nextOffset: null });
  const supported = await readTablePage('limit=25&offset=0&q=alpha', new AbortController().signal);
  assert.ok(supported.ok);
  assert.equal(supported.data.searchScope, 'database');
});
test('database writes use bounded requests and surface connection loss', async () => {
  const session = api.currentSession();
  session.expiresAt = Date.now() + 3600000;
  const requests = [];
  global.fetch = async (url, init) => {
    requests.push({ url: String(url), signal: init.signal });
    throw new Error('simulated network loss');
  };
  const query = await api.queryDatabase(session.botId, 'UPDATE test SET value = 1', true);
  const row = await api.changeDatabaseRow(session.botId, { action: 'insert', table: 'test', values: { id: '1' } });
  assert.deepEqual(query, { ok: false, status: 0 });
  assert.deepEqual(row, { ok: false, status: 0 });
  assert.equal(requests.length, 2);
  assert.ok(requests.every(entry => entry.signal instanceof AbortSignal));
});
test('uncertain update controls preserve exact IDs and reject mismatched bot responses', async () => {
  const updates = require(path.join(fixture, 'update-control-api.cjs'));
  const bot = api.currentSession().botId;
  api.currentSession().expiresAt = Date.now() + 3600000;
  const calls = [];
  global.fetch = async (url, init) => {
    calls.push({ url: String(url), init });
    if (init.method === 'POST') return Response.json({ botId: bot, updateId: '9223372036854775807', decision: 'retry' });
    return Response.json({ botId: bot, uncertain: [{ updateId: '9223372036854775807', startedAt: 1 }], limitedTo: 100 });
  };
  const list = await updates.listUncertainUpdates(bot);
  assert.ok(list.ok);
  assert.equal(list.data.uncertain[0].updateId, '9223372036854775807');
  const resolved = await updates.resolveUncertainUpdate(bot, '9223372036854775807', 'retry');
  assert.ok(resolved.ok);
  assert.equal(JSON.parse(calls[1].init.body).updateId, '9223372036854775807');
  assert.equal((await updates.resolveUncertainUpdate(bot, '9223372036854775808', 'retry')).status, 400);
  global.fetch = async () => Response.json({ botId: 'wrong', uncertain: [], limitedTo: 100 });
  assert.equal((await updates.listUncertainUpdates(bot)).status, 502);
  global.fetch = async () => Response.json({ botId: bot, uncertain: [{ updateId: 42, startedAt: 1 }], limitedTo: 100 });
  assert.equal((await updates.listUncertainUpdates(bot)).status, 502);
  global.fetch = async () => Response.json({ botId: bot,
    inbox: { total: 1, queued: 0, leased: 1, uncertain: 1 }, worker: { state: 'unknown', updatedAt: null } });
  const status = await updates.getUpdateStatus(bot);
  assert.ok(status.ok);
  assert.equal(status.data.inbox.uncertain, 1);
  global.fetch = async () => Response.json({ botId: bot,
    inbox: { total: 1, queued: 1, leased: 0, uncertain: 1 }, worker: { state: 'unknown', updatedAt: null } });
  assert.equal((await updates.getUpdateStatus(bot)).status, 502);
});
test('legacy completion visibility accepts older agents and rejects invalid records', async () => {
  const updates = require(path.join(fixture, 'update-control-api.cjs'));
  const bot = api.currentSession().botId;
  api.currentSession().expiresAt = Date.now() + 3600000;
  global.fetch = async () => Response.json({ botId: bot, uncertain: [],
    unverifiedReceipts: [{ updateId: '9223372036854775807', completedAt: 1 }], limitedTo: 100 });
  const list = await updates.listUncertainUpdates(bot);
  assert.ok(list.ok);
  assert.equal(list.data.unverifiedReceipts[0].updateId, '9223372036854775807');
  global.fetch = async () => Response.json({ botId: bot,
    uncertain: [{ updateId: '4', startedAt: 1, legacyRedelivery: true }], limitedTo: 100 });
  const held = await updates.listUncertainUpdates(bot);
  assert.ok(held.ok);
  assert.equal(held.data.uncertain[0].legacyRedelivery, true);
  global.fetch = async () => Response.json({ botId: bot,
    uncertain: [{ updateId: '4', startedAt: 1, legacyRedelivery: 'yes' }], limitedTo: 100 });
  assert.equal((await updates.listUncertainUpdates(bot)).status, 502);
  global.fetch = async () => Response.json({ botId: bot, uncertain: [{ updateId: '3', startedAt: 1 }],
    unverifiedReceipts: [{ updateId: '3', completedAt: 1 }], limitedTo: 100 });
  assert.equal((await updates.listUncertainUpdates(bot)).status, 502);
  global.fetch = async () => Response.json({ botId: bot, uncertain: [],
    unverifiedReceipts: [{ updateId: '3', completedAt: 8_640_000_001 }], limitedTo: 100 });
  assert.equal((await updates.listUncertainUpdates(bot)).status, 502);
  global.fetch = async () => Response.json({ botId: bot,
    inbox: { total: 0, queued: 0, leased: 0, uncertain: 0, unverifiedReceipts: 1, legacyFallbacks: 2 },
    worker: { state: 'unknown', updatedAt: null } });
  const status = await updates.getUpdateStatus(bot);
  assert.ok(status.ok);
  assert.equal(status.data.inbox.unverifiedReceipts, 1);
  assert.equal(status.data.inbox.legacyFallbacks, 2);
  global.fetch = async () => Response.json({ botId: bot,
    inbox: { total: 0, queued: 0, leased: 0, uncertain: 0, legacyFallbacks: -1 },
    worker: { state: 'unknown', updatedAt: null } });
  assert.equal((await updates.getUpdateStatus(bot)).status, 502);
  global.fetch = async () => Response.json({ botId: bot,
    inbox: { total: 0, queued: 0, leased: 0, uncertain: 0, unverifiedReceipts: -1 },
    worker: { state: 'unknown', updatedAt: null } });
  assert.equal((await updates.getUpdateStatus(bot)).status, 502);
});
test('update timing accepts old agents and rejects invalid or mismatched observations', async () => {
  const updates = require(path.join(fixture, 'update-control-api.cjs'));
  const bot = api.currentSession().botId;
  api.currentSession().expiresAt = Date.now() + 3600000;
  const response = worker => Response.json({ botId: bot,
    inbox: { total: 0, queued: 0, leased: 0, uncertain: 0 }, worker });
  global.fetch = async () => response({ state: 'idle', updatedAt: 100 });
  assert.ok((await updates.getUpdateStatus(bot)).ok);
  global.fetch = async () => response({ state: 'idle', updatedAt: 100, lastSuccessMs: 42, lastSuccessAt: 99 });
  const measured = await updates.getUpdateStatus(bot);
  assert.ok(measured.ok);
  assert.equal(measured.data.worker.lastSuccessMs, 42);
  for (const worker of [
    { state: 'idle', updatedAt: 100, lastSuccessMs: -1, lastSuccessAt: 99 },
    { state: 'idle', updatedAt: 100, lastSuccessMs: 3_600_001, lastSuccessAt: 99 },
    { state: 'idle', updatedAt: 100, lastSuccessMs: 1, lastSuccessAt: 101 },
    { state: 'idle', updatedAt: 100, lastSuccessMs: 1 },
    { state: 'unknown', updatedAt: null, lastSuccessMs: 1, lastSuccessAt: 99 },
  ]) {
    global.fetch = async () => response(worker);
    assert.equal((await updates.getUpdateStatus(bot)).status, 502);
  }
});
test('Git history is bot-scoped and validates bounded responses and cursors', async () => {
  const { getGitHistory } = require(path.join(fixture, 'git-history-api.cjs'));
  const session = api.currentSession(), bot = session.botId;
  session.expiresAt = Date.now() + 3600000;
  const hash = 'a'.repeat(40), calls = [];
  global.fetch = async (url, init) => {
    calls.push({ url: String(url), init });
    return Response.json({ botId: bot, state: 'ready', commits: Array.from({ length: 50 }, () => ({ id: hash,
      committedAt: 1, author: 'Owner', subject: 'Initial commit' })), nextCursor: hash + ':50', truncated: false });
  };
  const result = await getGitHistory(bot, null, new AbortController().signal);
  assert.ok(result.ok);
  assert.equal(result.data.commits[0].id, hash);
  assert.equal(calls[0].init.headers.Authorization, 'Bearer other');
  assert.equal((await getGitHistory(bot, hash + ':100001', new AbortController().signal)).status, 400);
  assert.equal((await getGitHistory('12345', null, new AbortController().signal)).status, 0);
  assert.equal(calls.length, 1);
  global.fetch = async () => Response.json({ botId: 'other', state: 'ready', commits: [], nextCursor: null, truncated: false });
  assert.equal((await getGitHistory(bot, null, new AbortController().signal)).status, 502);
  global.fetch = async () => Response.json({ botId: bot, state: { toString: 'invalid' }, commits: [], nextCursor: null, truncated: false });
  assert.equal((await getGitHistory(bot, null, new AbortController().signal)).status, 502);
  global.fetch = async () => Response.json({ botId: bot, state: 'no_head', commits: [], nextCursor: null, truncated: false });
  assert.ok((await getGitHistory(bot, null, new AbortController().signal)).ok);
  global.fetch = async () => Response.json({ botId: bot, state: 'ready', nextCursor: null, truncated: false,
    commits: [{ id: hash, committedAt: 1, author: '😀'.repeat(256), subject: '😀'.repeat(1024) }] });
  assert.ok((await getGitHistory(bot, null, new AbortController().signal)).ok);
  global.fetch = async () => Response.json({ botId: bot, state: 'ready', commits: [], nextCursor: hash + ':50', truncated: true });
  assert.equal((await getGitHistory(bot, null, new AbortController().signal)).status, 502);
  global.fetch = async () => Response.json({ botId: bot, state: 'ready', commits: [], nextCursor: hash + ':50', truncated: false });
  assert.equal((await getGitHistory(bot, null, new AbortController().signal)).status, 502);
  global.fetch = async () => new Response('{}', { status: 404 });
  assert.equal((await getGitHistory(bot, null, new AbortController().signal)).status, 404);
});
test.after(() => fs.rmSync(fixture, { recursive: true, force: true }));
