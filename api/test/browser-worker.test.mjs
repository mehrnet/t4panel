import assert from "node:assert/strict";
import { createHash, createHmac } from "node:crypto";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import worker from "../dist/browser-worker.js";

test("rejects malformed Basic credentials before database access", async () => {
  const env = { ACCESS: { prepare: () => { throw new Error("unexpected database access"); } } };
  for (const token of ["A".repeat(88) + "===", "A".repeat(89), "not-base64", "A".repeat(92)]) {
    const request = new Request("https://t4panel-api.mehrnet.com/v1/bot-session", {
      method: "POST", headers: { Origin: "https://t4panel.mehrnet.com", Authorization: "Basic " + token },
    });
    assert.equal((await worker.fetch(request, env)).status, 401);
  }
});

test("browser login reuses the stored digest and exchanges a scoped grant with the assigned zone", async (t) => {
  const botId = "8863203143";
  const password = "a".repeat(64);
  const digest = createHash("sha256").update(password).digest("hex");
  const key = "b".repeat(64);
  const env = {
    ACCESS: { prepare: () => ({ bind: (bot, hash) => ({ first: async () =>
      bot === botId && hash === digest ? { zone: "pizza", username: "aex_test_2_bot" } : null }) }) },
    ZONE_ROUTES: JSON.stringify({ pizza: { endpoint: "https://zone.example", key } }),
  };
  const now = Math.floor(Date.now() / 1000) * 1000;
  const exchange = t.mock.method(globalThis, "fetch", async (url, init) => {
    assert.equal(String(url), "https://zone.example/v1/session/refresh");
    assert.equal(init.redirect, "manual");
    const [claims, signature] = init.headers.Authorization.slice(7).split(".");
    assert.match(claims, /^exchange:8863203143:pizza:\d+:\d+$/);
    assert.equal(signature, createHmac("sha256", Buffer.from(key, "hex")).update(claims).digest("hex"));
    return Response.json({ accessToken: "fixture", expiresAt: now + 3600_000 });
  });
  const login = (token, origin = "https://t4panel.mehrnet.com") => worker.fetch(new Request(
    "https://t4panel-api.mehrnet.com/v1/bot-session",
    { method: "POST", headers: { Origin: origin,
      Authorization: "Basic " + Buffer.from(botId + ":" + token).toString("base64") } },
  ), env);
  assert.equal((await login(password, "https://example.net")).status, 403);
  assert.equal((await login("c".repeat(64))).status, 401);
  assert.equal(exchange.mock.callCount(), 0);
  assert.deepEqual(await (await login(password)).json(),
    { botId, username: "aex_test_2_bot", zoneId: "pizza", zoneEndpoint: "https://zone.example", accessToken: "fixture", expiresAt: now + 3600_000 });
});

test("additional zone routes cannot replace an existing zone", async (t) => {
  const bot = "8863203143", password = "a".repeat(64), key = "b".repeat(64);
  let assigned = "pizza";
  const env = { ACCESS: { prepare: () => ({ bind: () => ({ first: async () => ({ zone: assigned }) }) }) },
    ZONE_ROUTES: JSON.stringify({ pizza: { endpoint: "https://original.example", key } }),
    EXTRA_ZONE_ROUTES: JSON.stringify({ pizza: { endpoint: "https://wrong.example", key },
      "pizza-next": { endpoint: "https://new.example", key } }) };
  const exchange = t.mock.method(globalThis, "fetch", async () =>
    Response.json({ accessToken: "fixture", expiresAt: Date.now() + 30000 }));
  const login = () => worker.fetch(new Request("https://t4panel-api.mehrnet.com/v1/bot-session", {
    method: "POST", headers: { Origin: "https://t4panel.mehrnet.com",
      Authorization: "Basic " + Buffer.from(bot + ":" + password).toString("base64") },
  }), env);
  assert.equal((await (await login()).json()).zoneEndpoint, "https://original.example");
  assigned = "pizza-next";
  assert.equal((await (await login()).json()).zoneEndpoint, "https://new.example");
  env.EXTRA_ZONE_ROUTES = "invalid-json";
  assert.equal((await login()).status, 503);
  assigned = "pizza";
  assert.equal((await login()).status, 200);
  assert.equal(exchange.mock.callCount(), 3);
});

test("optional epoch sessions require an active matching authoritative owner", async (t) => {
  const bot = "8863203143", password = "a".repeat(64), key = "b".repeat(64);
  const db = new DatabaseSync(":memory:");
  t.after(() => db.close());
  db.exec(readFileSync(new URL("../migrations/0001_browser_access.sql", import.meta.url), "utf8"));
  db.exec(readFileSync(new URL("../migrations/0002_zone_inventory.sql", import.meta.url), "utf8"));
  db.exec(readFileSync(new URL("../migrations/0003_bot_username.sql", import.meta.url), "utf8"));
  db.exec(readFileSync(new URL("../migrations/0004_runtime_ownership_candidate.sql", import.meta.url), "utf8"));
  db.prepare("INSERT INTO bot_credentials(bot,digest) VALUES(?,?)")
    .run(bot, createHash("sha256").update(password).digest("hex"));
  db.prepare("INSERT INTO bot_placements(bot,zone,status) VALUES(?,?,'live')").run(bot, "pizza");
  db.prepare("INSERT INTO runtime_ownership_candidate(bot,owner_zone,epoch,phase) VALUES(?, 'pizza', 5, 'active')").run(bot);
  const env = { ENFORCE_ACCESS_EPOCH: "1", ZONE_ROUTES: JSON.stringify({ pizza: { endpoint: "https://zone.example", key } }),
    ACCESS: { prepare: (sql) => ({ bind: (...args) => ({ first: async () => db.prepare(sql).get(...args) ?? null }) }) } };
  const exchange = t.mock.method(globalThis, "fetch", async (_url, init) => {
    assert.match(init.headers.Authorization, /^Bearer exchange2:8863203143:pizza:5:\d+:\d+\.[0-9a-f]{64}$/);
    return Response.json({ accessToken: "fixture", expiresAt: Date.now() + 30000 });
  });
  const login = () => worker.fetch(new Request("https://t4panel-api.mehrnet.com/v1/bot-session", {
    method: "POST", headers: { Origin: "https://t4panel.mehrnet.com", Authorization: "Basic " + Buffer.from(bot + ":" + password).toString("base64") },
  }), env);
  assert.equal((await login()).status, 200);
  db.prepare("UPDATE bot_placements SET status='fenced' WHERE bot=?").run(bot);
  assert.equal((await login()).status, 503);
  db.prepare("UPDATE bot_placements SET status='' WHERE bot=?").run(bot);
  assert.equal((await login()).status, 503);
  db.prepare("UPDATE bot_placements SET status='live' WHERE bot=?").run(bot);
  db.prepare("UPDATE runtime_ownership_candidate SET phase='fencing',target_zone='pasta',operation_id=? WHERE bot=?").run("a".repeat(32), bot);
  assert.equal((await login()).status, 503);
  db.prepare("UPDATE runtime_ownership_candidate SET phase='active',owner_zone='pasta',target_zone=NULL,operation_id=NULL WHERE bot=?").run(bot);
  assert.equal((await login()).status, 503);
  db.prepare("DELETE FROM runtime_ownership_candidate WHERE bot=?").run(bot);
  assert.equal((await login()).status, 503);
  assert.equal(exchange.mock.callCount(), 1);
});

test("legacy session mode remains unchanged for existing installations", async (t) => {
  const bot = "8863203143", password = "a".repeat(64);
  const env = { ACCESS: { prepare: () => ({ bind: () => ({ first: async () => ({ zone: "pizza", status: "fenced" }) }) }) },
    ZONE_ROUTES: JSON.stringify({ pizza: { endpoint: "https://zone.example", key: "b".repeat(64) } }) };
  const exchange = t.mock.method(globalThis, "fetch", async (_url, init) => {
    assert.match(init.headers.Authorization, /^Bearer exchange:8863203143:pizza:/);
    return Response.json({ accessToken: "fixture", expiresAt: Date.now() + 30000 });
  });
  const response = await worker.fetch(new Request("https://t4panel-api.mehrnet.com/v1/bot-session", {
    method: "POST", headers: { Origin: "https://t4panel.mehrnet.com",
      Authorization: "Basic " + Buffer.from(bot + ":" + password).toString("base64") },
  }), env);
  assert.equal(response.status, 200);
  assert.equal(exchange.mock.callCount(), 1);
});

test("rejects oversized, malformed, expired and excessively long zone sessions", async (t) => {
  const env = {
    ACCESS: { prepare: () => ({ bind: () => ({ first: async () => ({ zone: "pizza" }) }) }) },
    ZONE_ROUTES: JSON.stringify({ pizza: { endpoint: "https://zone.example", key: "b".repeat(64) } }),
  };
  let body = "x".repeat(4097);
  t.mock.method(globalThis, "fetch", async () => new Response(body));
  const login = () => worker.fetch(new Request("https://t4panel-api.mehrnet.com/v1/bot-session", {
    method: "POST", headers: { Origin: "https://t4panel.mehrnet.com", Authorization: "Basic " + Buffer.from("8863203143:" + "a".repeat(64)).toString("base64") },
  }), env);
  assert.equal((await login()).status, 503);
  body = "not json";
  assert.equal((await login()).status, 503);
  body = JSON.stringify({ accessToken: "token", expiresAt: Date.now() - 1000 });
  assert.equal((await login()).status, 503);
  body = JSON.stringify({ accessToken: "token", expiresAt: Date.now() + 7200_000 });
  assert.equal((await login()).status, 503);
  body = JSON.stringify({ accessToken: "x".repeat(257), expiresAt: Date.now() + 1000 });
  assert.equal((await login()).status, 503);
});

test("times out when the zone sends headers but stalls the response body", async (t) => {
  const env = {
    ACCESS: { prepare: () => ({ bind: () => ({ first: async () => ({ zone: "pizza" }) }) }) },
    ZONE_ROUTES: JSON.stringify({ pizza: { endpoint: "https://zone.example", key: "b".repeat(64) } }),
  };
  t.mock.method(globalThis, "fetch", async (_url, init) => new Response(new ReadableStream({
    start(controller) { init.signal.addEventListener("abort", () => controller.error(new Error("aborted"))); },
  })));
  const request = new Request("https://t4panel-api.mehrnet.com/v1/bot-session", {
    method: "POST", headers: { Origin: "https://t4panel.mehrnet.com", Authorization: "Basic " + Buffer.from("8863203143:" + "a".repeat(64)).toString("base64") },
  });
  assert.equal((await worker.fetch(request, env)).status, 503);
});
