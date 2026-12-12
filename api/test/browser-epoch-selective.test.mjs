import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import worker from "../dist/browser-worker.js";
import { useAccessEpoch } from "../dist/browser-epoch.js";

const bot = "8863203143", peer = "8973044179", password = "a".repeat(64), key = "b".repeat(64);

function fixture(t) {
  const db = new DatabaseSync(":memory:");
  t.after(() => db.close());
  for (const name of ["0001_browser_access.sql", "0002_zone_inventory.sql", "0003_bot_username.sql",
    "0004_runtime_ownership_candidate.sql"]) {
    db.exec(readFileSync(new URL("../migrations/" + name, import.meta.url), "utf8"));
  }
  const digest = createHash("sha256").update(password).digest("hex");
  for (const id of [bot, peer]) {
    db.prepare("INSERT INTO bot_credentials(bot,digest) VALUES(?,?)").run(id, digest);
    db.prepare("INSERT INTO bot_placements(bot,zone,status) VALUES(?,'pizza','live')").run(id);
  }
  db.prepare("INSERT INTO runtime_ownership_candidate(bot,owner_zone,epoch,phase) VALUES(?,'pizza',5,'active')").run(bot);
  const env = { ENFORCE_ACCESS_EPOCH: "selective", ACCESS_EPOCH_BOTS: JSON.stringify([bot]),
    ZONE_ROUTES: JSON.stringify({ pizza: { endpoint: "https://zone.example", key } }),
    ACCESS: { prepare: (sql) => ({ bind: (...args) => ({ first: async () => db.prepare(sql).get(...args) ?? null }) }) } };
  const claims = [];
  t.mock.method(globalThis, "fetch", async (_url, init) => {
    claims.push(init.headers.Authorization);
    return Response.json({ accessToken: "fixture", expiresAt: Date.now() + 30000 });
  });
  const login = (id) => worker.fetch(new Request("https://t4panel-api.mehrnet.com/v1/bot-session", {
    method: "POST", headers: { Origin: "https://t4panel.mehrnet.com",
      Authorization: "Basic " + Buffer.from(id + ":" + password).toString("base64") },
  }), env);
  return { db, env, claims, login };
}

test("enforces ownership for enrolled bots without changing peer issuance", async (t) => {
  const { db, claims, login } = fixture(t);
  assert.equal((await login(bot)).status, 200);
  assert.match(claims[0], /^Bearer exchange2:8863203143:pizza:5:\d+:\d+\.[0-9a-f]{64}$/);
  assert.equal((await login(peer)).status, 200);
  assert.match(claims[1], /^Bearer exchange:8973044179:pizza:\d+:\d+\.[0-9a-f]{64}$/);
  db.prepare("UPDATE runtime_ownership_candidate SET phase='fencing', target_zone='pasta', operation_id=? WHERE bot=?")
    .run("a".repeat(32), bot);
  assert.equal((await login(bot)).status, 503);
  assert.equal((await login(peer)).status, 200);
  db.prepare("DELETE FROM runtime_ownership_candidate WHERE bot=?").run(bot);
  assert.equal((await login(bot)).status, 503);
  assert.equal(claims.length, 3);
});

test("rejects malformed, duplicate and absent rosters without issuing any sessions", async (t) => {
  const { env, claims, login } = fixture(t);
  for (const value of [undefined, "", "{}", "[]", "[1]", '["01"]', JSON.stringify([bot, bot]), " ".repeat(65537)]) {
    env.ACCESS_EPOCH_BOTS = value;
    assert.equal((await login(bot)).status, 503);
    assert.equal((await login(peer)).status, 503);
  }
  assert.equal(claims.length, 0);
});

test("retains the existing disabled and all-bots modes", () => {
  assert.equal(useAccessEpoch(undefined, undefined, bot), false);
  assert.equal(useAccessEpoch("0", undefined, bot), false);
  assert.equal(useAccessEpoch("1", undefined, peer), true);
  assert.throws(() => useAccessEpoch("unknown", undefined, bot));
});
