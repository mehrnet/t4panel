import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import worker from "../dist/browser-worker.js";
import { confirmTargetActive } from "../dist/runtime-ownership-activation.js";
import { activatePlacement } from "../dist/runtime-ownership-placement.js";
import { signFenceProof } from "../dist/runtime-ownership-proof.js";
import { targetPlacementDigest } from "../dist/runtime-target-placement.js";

const bot = "8863203143", peer = "8973044179", id = "a".repeat(32);
const key = new Uint8Array(32).fill(7), password = "b".repeat(64);
const placement = { bot, zone: "pasta", domain: "8863203143.pasta.test", packageKey: "mirzabot",
  packageVersion: "1.2.0", runtimeEvidence: "c".repeat(64) };

function fixture() {
  const sqlite = new DatabaseSync(":memory:");
  for (const migration of ["0001_browser_access.sql", "0002_zone_inventory.sql", "0003_bot_username.sql",
    "0004_runtime_ownership_candidate.sql", "0005_runtime_ownership_guard.sql", "0006_runtime_ownership_source.sql"]) {
    sqlite.exec(readFileSync(new URL("../migrations/" + migration, import.meta.url), "utf8"));
  }
  sqlite.prepare("INSERT INTO bot_credentials(bot,digest) VALUES(?,?)")
    .run(bot, createHash("sha256").update(password).digest("hex"));
  sqlite.prepare("INSERT INTO bot_placements(bot,zone,status) VALUES(?, 'pizza', 'live'), (?, 'pizza', 'live')").run(bot, peer);
  sqlite.prepare(`INSERT INTO runtime_ownership_candidate(bot,owner_zone,epoch,phase,target_zone,operation_id)
    VALUES(?, 'pizza', 2, 'fenced', 'pasta', ?)`).run(bot, id);
  const db = {
    prepare(sql) { return { sql, params: [], bind(...params) { this.params = params; return this; },
      async first() { return sqlite.prepare(this.sql).get(...this.params) ?? null; } }; },
    async batch(statements) {
      sqlite.exec("BEGIN IMMEDIATE");
      try {
        const results = statements.map(({ sql, params }) => ({ success: true, results: sqlite.prepare(sql).all(...params) }));
        sqlite.exec("COMMIT");
        return results;
      } catch (error) { sqlite.exec("ROLLBACK"); throw error; }
    },
  };
  return { sqlite, db };
}

test("the source-zone migration preserves existing active and fenced ownership rows", () => {
  const sqlite = new DatabaseSync(":memory:");
  try {
    sqlite.exec(readFileSync(new URL("../migrations/0004_runtime_ownership_candidate.sql", import.meta.url), "utf8"));
    sqlite.prepare(`INSERT INTO runtime_ownership_candidate(bot,owner_zone,epoch,phase,target_zone,operation_id)
      VALUES(?, 'pizza', 2, 'fenced', 'pasta', ?), (?, 'pizza', 1, 'active', NULL, NULL)`).run(bot, id, peer);
    sqlite.exec(readFileSync(new URL("../migrations/0006_runtime_ownership_source.sql", import.meta.url), "utf8"));
    const rows = sqlite.prepare("SELECT bot,phase,last_source_zone FROM runtime_ownership_candidate ORDER BY bot").all();
    assert.deepEqual(rows.map((row) => ({ ...row })), [
      { bot, phase: "fenced", last_source_zone: null }, { bot: peer, phase: "active", last_source_zone: null },
    ]);
  } finally { sqlite.close(); }
});

test("epoch sessions wait for the signed, independently verified target activation", async (t) => {
  const { sqlite, db } = fixture();
  t.after(() => sqlite.close());
  const ready = { bot, source: "pizza", target: "pasta", epoch: 2, operation: id,
    kind: "target_ready", evidence: await targetPlacementDigest(placement) };
  await activatePlacement(db, ready, await signFenceProof(ready, key), placement, async () => key, async () => true);
  assert.equal(sqlite.prepare("SELECT last_source_zone FROM runtime_ownership_candidate WHERE bot=?").get(bot).last_source_zone, "pizza");
  const env = { ACCESS: db, ENFORCE_ACCESS_EPOCH: "1",
    ZONE_ROUTES: JSON.stringify({ pasta: { endpoint: "https://zone.example", key: "b".repeat(64) } }) };
  const exchange = t.mock.method(globalThis, "fetch", async () => Response.json({ accessToken: "fixture", expiresAt: Date.now() + 30000 }));
  const login = () => worker.fetch(new Request("https://t4panel-api.mehrnet.com/v1/bot-session", {
    method: "POST", headers: { Origin: "https://t4panel.mehrnet.com",
      Authorization: "Basic " + Buffer.from(bot + ":" + password).toString("base64") },
  }), env);
  assert.equal((await login()).status, 503);
  assert.equal(exchange.mock.callCount(), 0);
  const running = { ...ready, kind: "target_running", epoch: 3, evidence: "d".repeat(64) };
  const tag = await signFenceProof(running, key);
  await assert.rejects(confirmTargetActive(db, ready, await signFenceProof(ready, key), async () => key, async () => true));
  await assert.rejects(confirmTargetActive(db, running, tag, async () => new Uint8Array(32), async () => true));
  await assert.rejects(confirmTargetActive(db, running, tag, async () => key, async () => false));
  for (const change of [{ bot: peer }, { source: "sushi" }, { target: "sushi" }, { epoch: 2 }, { operation: "e".repeat(32) }]) {
    const altered = { ...running, ...change };
    assert.equal(await confirmTargetActive(db, altered, await signFenceProof(altered, key), async () => key, async () => true), null);
  }
  assert.equal((await login()).status, 503);
  const verified = async (proof) => Object.isFrozen(proof) && proof.evidence === running.evidence;
  assert.equal((await confirmTargetActive(db, running, tag, async () => key, verified)).status, "live");
  assert.equal((await confirmTargetActive(db, running, tag, async () => key, verified)).status, "live");
  assert.equal((await login()).status, 200);
  assert.equal(exchange.mock.callCount(), 1);
  assert.equal(sqlite.prepare("SELECT zone FROM bot_placements WHERE bot=?").get(peer).zone, "pizza");
  sqlite.prepare("UPDATE bot_placements SET zone='sushi' WHERE bot=?").run(bot);
  assert.equal(await confirmTargetActive(db, running, tag, async () => key, verified), null);
});
