import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import { activatePlacement } from "../dist/runtime-ownership-placement.js";
import { signFenceProof } from "../dist/runtime-ownership-proof.js";

const bot = "8863203143", peer = "8973044179", id = "a".repeat(32), key = new Uint8Array(32).fill(3);
const proof = { bot, source: "pizza", target: "pasta", epoch: 2, operation: id,
  kind: "target_ready", evidence: "b".repeat(64) };

function fixture() {
  const sqlite = new DatabaseSync(":memory:");
  for (const migration of ["0001_browser_access.sql", "0004_runtime_ownership_candidate.sql", "0005_runtime_ownership_guard.sql"]) {
    sqlite.exec(readFileSync(new URL("../migrations/" + migration, import.meta.url), "utf8"));
  }
  sqlite.prepare("INSERT INTO bot_placements(bot,zone) VALUES(?, 'pizza')").run(bot);
  sqlite.prepare("INSERT INTO bot_placements(bot,zone) VALUES(?, 'pizza')").run(peer);
  sqlite.prepare("INSERT INTO runtime_ownership_candidate(bot,owner_zone,epoch,phase,target_zone,operation_id) VALUES(?, 'pizza', 2, 'fenced', 'pasta', ?)").run(bot, id);
  const db = {
    prepare(sql) { return { sql, params: [], bind(...params) { this.params = params; return this; } }; },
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

test("atomically changes ownership and session placement after target proof", async () => {
  const { sqlite, db } = fixture();
  try {
    const tag = await signFenceProof(proof, key);
    const result = await activatePlacement(db, proof, tag, async () => key, async () => true);
    assert.equal(result.owner_zone, "pasta");
    assert.equal(result.epoch, 3);
    assert.equal(result.last_operation_id, id);
    assert.equal(sqlite.prepare("SELECT zone FROM bot_placements WHERE bot=?").get(bot).zone, "pasta");
    assert.equal(sqlite.prepare("SELECT zone FROM bot_placements WHERE bot=?").get(peer).zone, "pizza");
    await assert.rejects(activatePlacement(db, proof, tag, async () => key, async () => true));
    assert.equal(sqlite.prepare("SELECT epoch FROM runtime_ownership_candidate WHERE bot=?").get(bot).epoch, 3);
    assert.equal(sqlite.prepare("SELECT COUNT(*) AS n FROM runtime_ownership_batch_guard").get().n, 0);
  } finally { sqlite.close(); }
});

test("stale placement or failed ownership update rolls the entire batch back", async () => {
  const { sqlite, db } = fixture();
  try {
    const tag = await signFenceProof(proof, key);
    sqlite.prepare("UPDATE bot_placements SET zone='sushi' WHERE bot=?").run(bot);
    await assert.rejects(activatePlacement(db, proof, tag, async () => key, async () => true));
    assert.equal(sqlite.prepare("SELECT zone FROM bot_placements WHERE bot=?").get(bot).zone, "sushi");
    assert.equal(sqlite.prepare("SELECT phase FROM runtime_ownership_candidate WHERE bot=?").get(bot).phase, "fenced");
    sqlite.prepare("UPDATE bot_placements SET zone='pizza' WHERE bot=?").run(bot);
    sqlite.exec("CREATE TRIGGER fail_activation BEFORE UPDATE ON runtime_ownership_candidate BEGIN SELECT RAISE(ABORT, 'fixture failure'); END");
    await assert.rejects(activatePlacement(db, proof, tag, async () => key, async () => true));
    assert.equal(sqlite.prepare("SELECT zone FROM bot_placements WHERE bot=?").get(bot).zone, "pizza");
    assert.equal(sqlite.prepare("SELECT phase FROM runtime_ownership_candidate WHERE bot=?").get(bot).phase, "fenced");
    await assert.rejects(activatePlacement(db, { ...proof, bot: peer }, tag, async () => key, async () => true));
    assert.equal(sqlite.prepare("SELECT zone FROM bot_placements WHERE bot=?").get(peer).zone, "pizza");
  } finally { sqlite.close(); }
});

test("target evidence is independently required before any activation", async () => {
  const { sqlite, db } = fixture();
  try {
    const tag = await signFenceProof(proof, key);
    const keyForZone = async () => key;
    await assert.rejects(activatePlacement(db, proof, tag, keyForZone), /Unverified target evidence/);
    await assert.rejects(activatePlacement(db, proof, tag, keyForZone, async (claim) => {
      assert.equal(Object.isFrozen(claim), true);
      assert.equal(claim.evidence, proof.evidence);
      return false;
    }), /Unverified target evidence/);
    await assert.rejects(activatePlacement(db, proof, tag, keyForZone, async () => { throw new Error("offline"); }), /offline/);
    assert.equal(sqlite.prepare("SELECT phase FROM runtime_ownership_candidate WHERE bot=?").get(bot).phase, "fenced");
    assert.equal(sqlite.prepare("SELECT zone FROM bot_placements WHERE bot=?").get(bot).zone, "pizza");
  } finally { sqlite.close(); }
});
