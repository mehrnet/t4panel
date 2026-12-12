const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const ts = require('typescript');

const fixture = fs.mkdtempSync(path.join(__dirname, '../../node_modules/.relocation-test-'));
for (const name of ['http', 'session-transport']) {
  let source = fs.readFileSync(path.join(__dirname, '../src', name + '.ts'), 'utf8');
  source = source.replace('from "./http"', 'from "./http.cjs"');
  const output = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
  fs.writeFileSync(path.join(fixture, name + '.cjs'), output);
}
const transport = require(path.join(fixture, 'session-transport.cjs'));

function state() {
  const now = Math.floor(Date.now() / 1000), deadline = now + 28800, botId = '8863203143';
  const signed = (zone, epoch, limit = deadline) => `zone2:${botId}:${zone}:${epoch}:${now + 1800}:${limit}.${'a'.repeat(64)}`;
  const old = { botId, zoneId: 'pizza', zoneEndpoint: 'https://pizza.example', accessToken: signed('pizza', 5), expiresAt: (now + 1800) * 1000 };
  const next = { botId, zoneId: 'pasta', zoneEndpoint: 'https://pasta.example', accessToken: signed('pasta', 7), expiresAt: (now + 1800) * 1000 };
  const peer = { botId: '8973044179', zoneId: 'sushi', zoneEndpoint: 'https://sushi.example', accessToken: 'peer', expiresAt: (now + 1800) * 1000 };
  const entries = new Map([[botId, old], [peer.botId, peer]]);
  let active = botId;
  const context = { apiOrigin: 'https://central.example', current: () => entries.get(active) ?? null,
    find: (id) => entries.get(id), save: (value) => entries.set(value.botId, value),
    valid: (value) => !!value && /^https:\/\//.test(value.zoneEndpoint) && typeof value.accessToken === 'string' };
  return { context, old, next, peer, entries, signed, setActive: (id) => { active = id; } };
}

test('concurrent safe reads relocate once and preserve path, credentials and peer account', async () => {
  const { context, old, next, peer, entries } = state(), calls = [];
  global.fetch = async (url, init) => {
    const target = new URL(url), authorization = new Headers(init.headers).get('Authorization');
    calls.push({ target, authorization, method: init.method ?? 'GET' });
    if (target.host === 'pizza.example') return new Response('{}', { status: 401 });
    if (target.host === 'central.example') { await new Promise(resolve => setTimeout(resolve, 20)); return Response.json(next); }
    assert.equal(target.host, 'pasta.example');
    assert.equal(target.pathname, '//untrusted.example/file');
    assert.equal(target.search, '?page=1');
    assert.equal(authorization, 'Bearer ' + next.accessToken);
    return Response.json({ entries: [] });
  };
  const url = 'https://pizza.example//untrusted.example/file?page=1';
  const init = { headers: { Authorization: 'Bearer ' + old.accessToken } };
  const [first, second] = await Promise.all([
    transport.zoneRequest(context, old, url, init), transport.zoneRequest(context, old, url, init),
  ]);
  assert.ok(first.ok && second.ok);
  assert.equal(calls.filter(call => call.target.host === 'central.example').length, 1);
  assert.equal(calls.filter(call => call.target.host === 'pasta.example').length, 2);
  assert.deepEqual(entries.get(old.botId), next);
  assert.equal(entries.get(peer.botId), peer);
});

test('a moved mutation is never repeated and lost responses remain unknown', async () => {
  for (const failed of [401, 0]) {
    const { context, old, next } = state(), calls = [];
    global.fetch = async (url, init) => {
      calls.push({ url: String(url), method: init.method ?? 'GET' });
      if (String(url).startsWith('https://central.example')) return Response.json(next);
      if (failed === 0) throw new Error('connection lost');
      return new Response('{}', { status: 401 });
    };
    const result = await transport.zoneRequest(context, old, 'https://pizza.example/v1/files/8863203143', {
      method: 'PUT', headers: { Authorization: 'Bearer ' + old.accessToken }, body: 'edit',
    });
    assert.deepEqual(result, failed === 401 ? { ok: false, status: 409, error: 'session_moved_retry' }
      : { ok: false, status: 0, error: 'outcome_unknown_after_move' });
    assert.equal(calls.filter(call => call.method === 'PUT').length, 1);
    assert.deepEqual(context.current(), next);
  }
});

test('a late read follows a completed relocation, including an old successful response', async () => {
  for (const status of [200, 401]) {
    const { context, old, next } = state(), calls = [];
    let release;
    global.fetch = async (url) => {
      calls.push(String(url));
      if (String(url).startsWith('https://pizza.example')) {
        await new Promise(resolve => { release = resolve; });
        return Response.json({ zone: 'old' }, { status });
      }
      if (String(url).startsWith('https://central.example')) return Response.json(next);
      assert.ok(String(url).startsWith('https://pasta.example'));
      return Response.json({ zone: 'new' });
    };
    const pending = transport.zoneRequest(context, old, 'https://pizza.example/v1/files/8863203143', {
      headers: { Authorization: 'Bearer ' + old.accessToken },
    });
    for (let i = 0; !release && i < 100; i++) await new Promise(resolve => setTimeout(resolve, 1));
    assert.ok(release);
    assert.ok((await transport.relocateSession(context, old)).ok);
    release();
    assert.deepEqual(await pending, { ok: true, data: { zone: 'new' } });
    assert.equal(calls.filter(url => url.startsWith('https://central.example')).length, 1);
    assert.equal(calls.filter(url => url.startsWith('https://pasta.example')).length, 1);
  }
});

test('a late write is never replayed after relocation, even when its outcome is uncertain', async () => {
  for (const status of [200, 401, 0]) {
    const { context, old, next } = state(), calls = [];
    let release;
    global.fetch = async (url, init) => {
      calls.push({ url: String(url), method: init.method ?? 'GET' });
      if (String(url).startsWith('https://central.example')) return Response.json(next);
      await new Promise(resolve => { release = resolve; });
      if (status === 0) throw new Error('lost response');
      return Response.json({ ok: true }, { status });
    };
    const pending = transport.zoneRequest(context, old, 'https://pizza.example/v1/files/8863203143', {
      method: 'PUT', headers: { Authorization: 'Bearer ' + old.accessToken }, body: 'edit',
    });
    for (let i = 0; !release && i < 100; i++) await new Promise(resolve => setTimeout(resolve, 1));
    assert.ok(release);
    assert.ok((await transport.relocateSession(context, old)).ok);
    release();
    const expected = status === 200 ? { ok: true, data: { ok: true } }
      : status === 401 ? { ok: false, status: 409, error: 'session_moved_retry' }
        : { ok: false, status: 0, error: 'outcome_unknown_after_move' };
    assert.deepEqual(await pending, expected);
    assert.equal(calls.filter(call => call.method === 'PUT').length, 1);
  }
});

test('an in-flight read can use its refreshed successor without accepting a new sign-in', async () => {
  for (const replace of [false, true]) {
    const { context, old } = state(), calls = [];
    let release;
    global.fetch = async (url, init) => {
      const authorization = new Headers(init.headers).get('Authorization');
      calls.push({ url: String(url), authorization });
      if (String(url).endsWith('/v1/session/refresh')) {
        return Response.json({ accessToken: old.accessToken + '-refreshed', expiresAt: old.expiresAt + 1000 });
      }
      if (authorization === 'Bearer ' + old.accessToken) {
        await new Promise(resolve => { release = resolve; });
        return new Response('{}', { status: 401 });
      }
      return Response.json({ ok: true });
    };
    const pending = transport.zoneRequest(context, old, 'https://pizza.example/v1/files/8863203143', {
      headers: { Authorization: 'Bearer ' + old.accessToken },
    });
    for (let i = 0; !release && i < 100; i++) await new Promise(resolve => setTimeout(resolve, 1));
    assert.ok(release);
    assert.ok((await transport.refreshSession(context, old)).ok);
    assert.equal(transport.sessionFollows(old, context.current()), true);
    if (replace) context.save({ ...context.current(), accessToken: 'new-sign-in' });
    if (replace) assert.equal(transport.sessionFollows(old, context.current()), false);
    release();
    assert.deepEqual(await pending, replace ? { ok: false, status: 0 } : { ok: true, data: { ok: true } });
    assert.equal(calls.length, replace ? 2 : 3);
  }
});

test('unavailable, disabled or malformed relocation does not replace the session', async () => {
  for (const failure of [503, 404, 502]) {
    const { context, old, next } = state();
    global.fetch = async (url) => String(url).startsWith('https://central.example')
      ? failure === 502 ? Response.json({ ...next, botId: '8973044179' }) : new Response('{}', { status: failure })
      : new Response('{}', { status: 401 });
    const result = await transport.zoneRequest(context, old, 'https://pizza.example/v1/files/8863203143', {
      headers: { Authorization: 'Bearer ' + old.accessToken },
    });
    assert.equal(result.status, failure === 404 ? 401 : failure);
    assert.equal(context.current(), old);
  }
});

test('refresh can relocate once and never extends the original deadline', async () => {
  const { context, old, next, signed } = state(), calls = [];
  old.expiresAt = Date.now() + 60000;
  global.fetch = async (url) => {
    calls.push(String(url));
    if (String(url).startsWith('https://pizza.example')) return new Response('{}', { status: 401 });
    await new Promise(resolve => setTimeout(resolve, 20));
    return Response.json(next);
  };
  const [first, second] = await Promise.all([
    transport.freshSession(context, old.botId), transport.freshSession(context, old.botId),
  ]);
  assert.ok(first.ok && second.ok);
  assert.equal(calls.filter(url => url.includes('/v1/session/relocate')).length, 1);
  assert.deepEqual(context.current(), next);
  const changed = state();
  global.fetch = async () => Response.json({ ...changed.next, accessToken: signed('pasta', 7, Math.floor(Date.now() / 1000) + 30000) });
  const rejected = await transport.relocateSession(changed.context, changed.old);
  assert.equal(rejected.status, 502);
  assert.equal(changed.context.current(), changed.old);
});

test('a late relocation cannot overwrite a newer sign-in for the same bot', async () => {
  const { context, old, next, signed } = state();
  let release;
  global.fetch = async () => {
    await new Promise(resolve => { release = resolve; });
    return Response.json(next);
  };
  const pending = transport.relocateSession(context, old);
  for (let i = 0; !release && i < 100; i++) await new Promise(resolve => setTimeout(resolve, 1));
  assert.ok(release);
  const replacement = { ...old, accessToken: signed('pizza', 5), expiresAt: old.expiresAt + 1000 };
  context.save(replacement);
  release();
  assert.deepEqual(await pending, { ok: false, status: 0 });
  assert.equal(context.current(), replacement);
});

test('switching accounts while relocation is pending never retries under the old account', async () => {
  const { context, old, next, peer, setActive } = state(), calls = [];
  let release;
  global.fetch = async (url) => {
    calls.push(String(url));
    if (String(url).startsWith('https://pizza.example')) return new Response('{}', { status: 401 });
    if (String(url).startsWith('https://central.example')) {
      await new Promise(resolve => { release = resolve; });
      return Response.json(next);
    }
    throw new Error('unexpected retry');
  };
  const pending = transport.zoneRequest(context, old, 'https://pizza.example/v1/files/8863203143', {
    headers: { Authorization: 'Bearer ' + old.accessToken },
  });
  for (let i = 0; !release && i < 100; i++) await new Promise(resolve => setTimeout(resolve, 1));
  assert.ok(release);
  setActive(peer.botId);
  release();
  assert.deepEqual(await pending, { ok: false, status: 0 });
  assert.equal(context.current(), peer);
  assert.equal(calls.filter(url => url.startsWith('https://pasta.example')).length, 0);
});

test('canceled and mismatched requests cannot trigger relocation', async () => {
  const { context, old } = state(), calls = [];
  const controller = new AbortController();
  global.fetch = async (url) => { calls.push(String(url)); controller.abort(); return new Response('{}', { status: 401 }); };
  await transport.zoneRequest(context, old, 'https://pizza.example/v1/files/8863203143', {
    headers: { Authorization: 'Bearer ' + old.accessToken }, signal: controller.signal,
  });
  await transport.zoneRequest(context, old, 'https://pizza.example/v1/files/8863203143', {
    headers: { Authorization: 'Bearer wrong' },
  });
  assert.equal(calls.length, 2);
  assert.ok(calls.every(url => url.startsWith('https://pizza.example')));
});

test('downloads and bounded reports retry only after a verified relocation', async () => {
  for (const kind of ['download', 'report']) {
    const { context, old, next } = state(), calls = [];
    global.fetch = async (url) => {
      calls.push(String(url));
      if (String(url).startsWith('https://pizza.example')) return new Response('{}', { status: 401 });
      if (String(url).startsWith('https://central.example')) return Response.json(next);
      assert.ok(String(url).startsWith('https://pasta.example'));
      return new Response('fixture');
    };
    const url = 'https://pizza.example/v1/files/8863203143/file';
    const result = kind === 'download' ? await transport.zoneDownload(context, old, url)
      : await transport.zoneParsed(context, old, url, new AbortController().signal, response => response.text());
    assert.ok(result.ok);
    assert.equal(kind === 'download' ? await result.data.text() : result.data, 'fixture');
    assert.equal(calls.length, 3);
  }
});

test.after(() => fs.rmSync(fixture, { recursive: true, force: true }));
