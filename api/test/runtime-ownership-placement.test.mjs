import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import { activatePlacement } from "../dist/runtime-ownership-placement.js";
import { signFenceProof } from "../dist/runtime-ownership-proof.js";
import { targetPlacementDigest } from "../dist/runtime-target-placement.js";

const bot = "8863203143", peer = "8973044179", id = "a".repeat(32), key = new Uint8Array(32).fill(3);
const placement = { bot, zone: "pasta", domain: "8863203143.pasta.test", packageKey: "mirzabot",
  packageVersion: "1.2.0", runtimeEvidence: "b".repeat(64) };
const proof = { bot, source: "pizza", target: "pasta", epoch: 2, operation: id,
  kind: "target_ready", evidence: await targetPlacementDigest(placement) };

function fixture() {
  const sqlite = new DatabaseSync(":memory:");
  for (const migration of ["0001_browser_access.sql", "0002_zone_inventory.sql", "0003_bot_username.sql",
    "0004_runtime_ownership_candidate.sql", "0005_runtime_ownership_guard.sql", "0006_runtime_ownership_source.sql"]) {
    sqlite.exec(readFileSync(new URL("../migrations/" + migration, import.meta.url), "utf8"));
  }
  sqlite.prepare(`INSERT INTO bot_placements(bot,zone,domain,status,package_key,package_version,source_updated_at)
    VALUES(?, 'pizza', '8863203143.pizza.test', 'live', 'old', '0.1', 42)`).run(bot);
  sqlite.prepare("INSERT INTO bot_placements(bot,zone,domain) VALUES(?, 'pizza', '8973044179.pizza.test')").run(peer);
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
    const result = await activatePlacement(db, proof, tag, placement, async () => key, async () => true);
    assert.equal(result.owner_zone, "pasta");
    assert.equal(result.epoch, 3);
    assert.equal(result.last_operation_id, id);
    assert.deepEqual({ ...sqlite.prepare(`SELECT zone,domain,status,package_key,package_version,source_updated_at
      FROM bot_placements WHERE bot=?`).get(bot) }, { zone: "pasta", domain: placement.domain, status: "fenced",
      package_key: placement.packageKey, package_version: placement.packageVersion, source_updated_at: null });
    assert.equal(sqlite.prepare("SELECT zone FROM bot_placements WHERE bot=?").get(peer).zone, "pizza");
    await assert.rejects(activatePlacement(db, proof, tag, placement, async () => key, async () => true));
    assert.equal(sqlite.prepare("SELECT epoch FROM runtime_ownership_candidate WHERE bot=?").get(bot).epoch, 3);
    assert.equal(sqlite.prepare("SELECT COUNT(*) AS n FROM runtime_ownership_batch_guard").get().n, 0);
  } finally { sqlite.close(); }
});

test("stale placement or failed ownership update rolls the entire batch back", async () => {
  const { sqlite, db } = fixture();
  try {
    const tag = await signFenceProof(proof, key);
    sqlite.prepare("UPDATE bot_placements SET zone='sushi' WHERE bot=?").run(bot);
    await assert.rejects(activatePlacement(db, proof, tag, placement, async () => key, async () => true));
    assert.equal(sqlite.prepare("SELECT zone FROM bot_placements WHERE bot=?").get(bot).zone, "sushi");
    assert.equal(sqlite.prepare("SELECT phase FROM runtime_ownership_candidate WHERE bot=?").get(bot).phase, "fenced");
    sqlite.prepare("UPDATE bot_placements SET zone='pizza' WHERE bot=?").run(bot);
    sqlite.exec("CREATE TRIGGER fail_activation BEFORE UPDATE ON runtime_ownership_candidate BEGIN SELECT RAISE(ABORT, 'fixture failure'); END");
    await assert.rejects(activatePlacement(db, proof, tag, placement, async () => key, async () => true));
    assert.equal(sqlite.prepare("SELECT zone FROM bot_placements WHERE bot=?").get(bot).zone, "pizza");
    assert.equal(sqlite.prepare("SELECT phase FROM runtime_ownership_candidate WHERE bot=?").get(bot).phase, "fenced");
    await assert.rejects(activatePlacement(db, { ...proof, bot: peer }, tag, placement, async () => key, async () => true));
    assert.equal(sqlite.prepare("SELECT zone FROM bot_placements WHERE bot=?").get(peer).zone, "pizza");
  } finally { sqlite.close(); }
});

test("target evidence is independently required before any activation", async () => {
  const { sqlite, db } = fixture();
  try {
    const tag = await signFenceProof(proof, key);
    const keyForZone = async () => key;
    await assert.rejects(activatePlacement(db, proof, tag, placement, keyForZone), /Unverified target evidence/);
    await assert.rejects(activatePlacement(db, proof, tag, placement, keyForZone, async (claim, target) => {
      assert.equal(Object.isFrozen(claim), true);
      assert.equal(Object.isFrozen(target), true);
      assert.equal(claim.evidence, proof.evidence);
      return false;
    }), /Unverified target evidence/);
    await assert.rejects(activatePlacement(db, proof, tag, placement, keyForZone, async () => { throw new Error("offline"); }), /offline/);
    assert.equal(sqlite.prepare("SELECT phase FROM runtime_ownership_candidate WHERE bot=?").get(bot).phase, "fenced");
    assert.equal(sqlite.prepare("SELECT zone FROM bot_placements WHERE bot=?").get(bot).zone, "pizza");
  } finally { sqlite.close(); }
});

test("target metadata is signed, canonical and scoped to the same bot and zone", async () => {
  const { sqlite, db } = fixture();
  try {
    const tag = await signFenceProof(proof, key);
    for (const change of [{ domain: "other.pasta.test" }, { packageVersion: "1.3.0" },
      { runtimeEvidence: "c".repeat(64) }, { bot: peer }, { zone: "sushi" }]) {
      await assert.rejects(activatePlacement(db, proof, tag, { ...placement, ...change }, async () => key, async () => true));
    }
    for (const domain of ["", "localhost", "UPPER.test", "bad..test", "x.test.", "x.test:443", "127.0.0.1"]) {
      await assert.rejects(targetPlacementDigest({ ...placement, domain }), /Invalid target placement/);
    }
    await assert.rejects(targetPlacementDigest({ ...placement, packageKey: "", packageVersion: "1" }));
    await assert.rejects(targetPlacementDigest({ ...placement, unexpected: true }));
    assert.equal(sqlite.prepare("SELECT phase FROM runtime_ownership_candidate WHERE bot=?").get(bot).phase, "fenced");
    assert.equal(sqlite.prepare("SELECT domain FROM bot_placements WHERE bot=?").get(bot).domain, "8863203143.pizza.test");
  } finally { sqlite.close(); }
});

test("a peer's equivalent hostname prevents activation and leaves all metadata intact", async () => {
  const { sqlite, db } = fixture();
  try {
    const tag = await signFenceProof(proof, key);
    sqlite.prepare("UPDATE bot_placements SET domain=? WHERE bot=?").run("8863203143.PASTA.test.", peer);
    await assert.rejects(activatePlacement(db, proof, tag, placement, async () => key, async () => true));
    assert.deepEqual({ ...sqlite.prepare("SELECT zone,domain,status,source_updated_at FROM bot_placements WHERE bot=?").get(bot) },
      { zone: "pizza", domain: "8863203143.pizza.test", status: "live", source_updated_at: 42 });
    assert.equal(sqlite.prepare("SELECT domain FROM bot_placements WHERE bot=?").get(peer).domain, "8863203143.PASTA.test.");
  } finally { sqlite.close(); }
});

test("async key lookup cannot change the metadata being verified", async () => {
  const { sqlite, db } = fixture();
  try {
    const input = { ...placement };
    const tag = await signFenceProof(proof, key);
    const result = await activatePlacement(db, proof, tag, input, async () => {
      input.domain = "changed.pasta.test";
      return key;
    }, async (_claim, target) => target.domain === placement.domain);
    assert.equal(result.owner_zone, "pasta");
    assert.equal(sqlite.prepare("SELECT domain FROM bot_placements WHERE bot=?").get(bot).domain, placement.domain);
  } finally { sqlite.close(); }
});
