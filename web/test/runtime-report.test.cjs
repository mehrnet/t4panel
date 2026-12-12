const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const ts = require('typescript');

const fixture = fs.mkdtempSync(path.join(__dirname, '../../node_modules/.runtime-report-test-'));
const source = fs.readFileSync(path.join(__dirname, '../src/runtime-report.ts'), 'utf8');
const output = ts.transpileModule(source, { compilerOptions: {
  module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022,
} }).outputText;
fs.writeFileSync(path.join(fixture, 'runtime-report.cjs'), output);
const { parseRuntimeReport, readRuntimeReport } = require(path.join(fixture, 'runtime-report.cjs'));
test.after(() => fs.rmSync(fixture, { recursive: true, force: true }));

function report() {
  return { lifecycle: { state: 'running', canChange: true }, php: { health: 'reachable' },
    webhook: { health: 'unknown', urlState: 'matching', pendingUpdates: 3, observedAt: 100 },
    scheduler: { health: 'active', enabled: true, activity: 'waiting', queuedSince: 99,
      lastStart: 90, lastFinish: 95, exitCode: 0, attempts: 3, succeeded: 2, failed: 1 },
    logs: { phpErrorTail: 'synthetic error' } };
}

test('accepts supported and older reports while binding an explicit bot ID', () => {
  const legacy = report();
  const result = parseRuntimeReport(legacy, '12345');
  assert.equal(result.lifecycle.state, 'running');
  assert.equal(result.scheduler.attempts, 3);
  assert.equal(result.webhook.pendingUpdates, 3);
  assert.equal(result.logs.phpErrorTail, 'synthetic error');
  assert.equal(result.logs.cronTail, undefined);
  assert.equal(parseRuntimeReport({ ...legacy, logs: { ...legacy.logs, cronTail: 'scheduled' } }, '12345').logs.cronTail, 'scheduled');
  assert.equal(parseRuntimeReport({ ...legacy, logs: { ...legacy.logs, cronTail: null } }, '12345').logs.cronTail, null);
  assert.ok(parseRuntimeReport({ ...legacy, botId: '12345' }, '12345'));
  assert.equal(parseRuntimeReport({ ...legacy, botId: '67890' }, '12345'), undefined);
  const withoutLifecycle = report();
  delete withoutLifecycle.lifecycle;
  assert.deepEqual(parseRuntimeReport(withoutLifecycle, '12345').lifecycle, { state: 'unknown', canChange: false });
});

test('rejects malformed health and never enables controls from invalid data', () => {
  const valid = report();
  for (const bad of [null, [], {}, { ...valid, lifecycle: null },
    { ...valid, lifecycle: { state: 'running', canChange: 'true' } },
    { ...valid, php: { health: 'healthy' } }, { ...valid, webhook: { health: 'invented' } },
    { ...valid, scheduler: { health: 'active-ish' } }, { ...valid, logs: { phpErrorTail: 4 } },
    { ...valid, logs: { phpErrorTail: null, cronTail: 4 } },
    { ...valid, logs: { phpErrorTail: null, cronTail: 'x'.repeat(65537) } }]) {
    assert.equal(parseRuntimeReport(bad, '12345'), undefined);
  }
});

test('drops invalid optional observations, unsafe numbers and unrecognized fields', () => {
  const valid = report();
  valid.webhook.pendingUpdates = -1;
  valid.webhook.observedAt = 8640000001;
  valid.scheduler.enabled = 'true';
  valid.scheduler.attempts = Number.MAX_SAFE_INTEGER + 1;
  valid.scheduler.lastStart = 1.5;
  valid.scheduler.exitCode = 2147483648;
  valid.scheduler.secret = 'must not be returned';
  const result = parseRuntimeReport(valid, '12345');
  assert.equal(result.webhook.urlState, undefined);
  assert.equal(result.scheduler.enabled, null);
  assert.equal(result.scheduler.attempts, undefined);
  assert.equal(result.scheduler.lastStart, undefined);
  assert.equal(result.scheduler.exitCode, null);
  assert.equal(result.scheduler.secret, undefined);
});

test('bounds and validates streamed response bodies', async () => {
  assert.ok(await readRuntimeReport(Response.json(report()), '12345'));
  assert.equal(await readRuntimeReport(new Response('{}', { status: 503 }), '12345'), undefined);
  assert.equal(await readRuntimeReport(new Response('{'), '12345'), undefined);
  assert.equal(await readRuntimeReport(new Response('{}', { headers: { 'content-length': '262145' } }), '12345'), undefined);
  const oversized = new Response('x'.repeat(262145));
  assert.equal(await readRuntimeReport(oversized, '12345'), undefined);
  assert.equal(await readRuntimeReport(new Response(Uint8Array.from([0xff])), '12345'), undefined);
  let cancelled = false;
  const stream = new ReadableStream({ cancel() { cancelled = true; } });
  const declared = new Response(stream, { headers: { 'content-length': '262145' } });
  assert.equal(await readRuntimeReport(declared, '12345'), undefined);
  assert.equal(cancelled, true);
});
