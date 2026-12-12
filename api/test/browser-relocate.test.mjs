import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import worker from "../dist/browser-worker.js";

const bot = "8863203143", peer = "8973044179", sourceKey = "a".repeat(64), targetKey = "b".repeat(64);
const operation = "c".repeat(32);
function signed(claims, key = sourceKey) {
  return claims + "." + createHmac("sha256", Buffer.from(key, "hex")).update(claims).digest("hex");
}
function request(token, origin = "https://t4panel.mehrnet.com") {
  return new Request("https://t4panel-api.mehrnet.com/v1/session/relocate", {
    method: "POST", headers: { Origin: origin, Authorization: "Bearer " + token },
  });
}
function fixture(t, duringExchange = () => {}) {
  const db = new DatabaseSync(":memory:");
  t.after(() => db.close());
  for (const migration of ["0001_browser_access.sql", "0002_zone_inventory.sql", "0003_bot_username.sql",
    "0004_runtime_ownership_candidate.sql", "0005_runtime_ownership_guard.sql", "0006_runtime_ownership_source.sql"]) {
    db.exec(readFileSync(new URL("../migrations/" + migration, import.meta.url), "utf8"));
  }
  db.prepare("INSERT INTO bot_placements(bot,zone,status,username) VALUES(?,'pasta','live','example_bot')").run(bot);
  db.prepare("INSERT INTO bot_placements(bot,zone,status) VALUES(?,'pizza','live')").run(peer);
  db.prepare(`INSERT INTO runtime_ownership_candidate(bot,owner_zone,epoch,phase,last_source_zone,last_operation_id)
    VALUES(?,'pasta',7,'active','pizza',?)`).run(bot, operation);
  const env = { ENABLE_SESSION_RELOCATION: "1", ENFORCE_ACCESS_EPOCH: "selective", ACCESS_EPOCH_BOTS: JSON.stringify([bot]),
    ZONE_ROUTES: JSON.stringify({ pizza: { endpoint: "https://pizza.example", key: sourceKey },
      pasta: { endpoint: "https://pasta.example", key: targetKey } }),
    ACCESS: { prepare: (sql) => ({ bind: (...args) => ({ first: async () => db.prepare(sql).get(...args) ?? null }) }) } };
  const now = Math.floor(Date.now() / 1000), deadline = now + 14400;
  const token = signed(`zone2:${bot}:pizza:5:${now + 600}:${deadline}`);
  const exchanges = [];
  t.mock.method(globalThis, "fetch", async (url, init) => {
    exchanges.push(init.headers.Authorization);
    assert.equal(String(url), "https://pasta.example/v1/session/refresh");
    const [claims, signature] = init.headers.Authorization.slice(7).split(".");
    assert.match(claims, new RegExp(`^relocate2:${bot}:pasta:7:[0-9]+:${deadline}$`));
    assert.equal(signature, createHmac("sha256", Buffer.from(targetKey, "hex")).update(claims).digest("hex"));
    await duringExchange(db);
    return Response.json({ accessToken: "target-session", expiresAt: Date.now() + 30000 });
  });
  return { db, env, now, deadline, token, exchanges };
}

test("moves an authenticated prior-epoch session without extending its deadline", async (t) => {
  const { env, token, exchanges } = fixture(t);
  const response = await worker.fetch(request(token), env);
  assert.equal(response.status, 200);
  const { expiresAt, ...data } = await response.json();
  assert.ok(Number.isSafeInteger(expiresAt) && expiresAt > Date.now());
  assert.deepEqual(data, { botId: bot, username: "example_bot", zoneId: "pasta",
    zoneEndpoint: "https://pasta.example", accessToken: "target-session" });
  assert.equal(exchanges.length, 1);
});

test("does not return a session if ownership changes while the target is responding", async (t) => {
  const { env, token, exchanges } = fixture(t, async (db) => {
    db.prepare("UPDATE bot_placements SET status='fenced' WHERE bot=?").run(bot);
  });
  assert.equal((await worker.fetch(request(token), env)).status, 503);
  assert.equal(exchanges.length, 1);
});

test("does not relocate malformed, expired, legacy, foreign or forged sessions", async (t) => {
  const { env, now, deadline, token, exchanges } = fixture(t);
  const invalid = ["", token + "x", signed(`zone:${bot}:pizza:${now + 30}:${deadline}`),
    signed(`zone2:${bot}:pizza:5:${now - 1}:${deadline}`),
    signed(`zone2:${bot}:pizza:5:${now + 3601}:${deadline}`),
    signed(`zone2:${bot}:pizza:5:${now + 30}:${now + 28801}`),
    signed(`zone2:${bot}:pizza:5:${now + 30}:${deadline}`, targetKey),
    signed(`zone2:${peer}:pizza:5:${now + 30}:${deadline}`)];
  for (const value of invalid) assert.notEqual((await worker.fetch(request(value), env)).status, 200);
  assert.equal((await worker.fetch(request(token, "https://other.example"), env)).status, 403);
  env.ENABLE_SESSION_RELOCATION = "0";
  assert.equal((await worker.fetch(request(token), env)).status, 404);
  assert.equal(exchanges.length, 0);
});

test("requires an active, matching immediate predecessor and target placement", async (t) => {
  const { db, env, token, exchanges } = fixture(t);
  const cases = [
    ["UPDATE bot_placements SET status='fenced' WHERE bot=?", "UPDATE bot_placements SET status='live' WHERE bot=?"],
    ["UPDATE runtime_ownership_candidate SET epoch=9 WHERE bot=?", "UPDATE runtime_ownership_candidate SET epoch=7 WHERE bot=?"],
    ["UPDATE runtime_ownership_candidate SET last_source_zone='sushi' WHERE bot=?", "UPDATE runtime_ownership_candidate SET last_source_zone='pizza' WHERE bot=?"],
    ["UPDATE runtime_ownership_candidate SET owner_zone='sushi' WHERE bot=?", "UPDATE runtime_ownership_candidate SET owner_zone='pasta' WHERE bot=?"],
    ["UPDATE runtime_ownership_candidate SET last_operation_id=NULL WHERE bot=?", `UPDATE runtime_ownership_candidate SET last_operation_id='${operation}' WHERE bot=?`],
  ];
  for (const [change, restore] of cases) {
    db.prepare(change).run(bot);
    assert.equal((await worker.fetch(request(token), env)).status, 503);
    db.prepare(restore).run(bot);
  }
  env.ACCESS_EPOCH_BOTS = JSON.stringify([peer]);
  assert.equal((await worker.fetch(request(token), env)).status, 503);
  assert.equal(exchanges.length, 0);
});
