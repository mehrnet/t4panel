import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import { Worker } from "node:worker_threads";
import { abortFence, beginFence, confirmFence, readOwnership } from "../dist/runtime-ownership-candidate.js";
import { signFenceProof } from "../dist/runtime-ownership-proof.js";
import { applyOwnershipProof } from "../dist/runtime-ownership-verified.js";

const bot = "8863203143", peer = "8973044179", id = "a".repeat(32);
function fixture() {
  const sqlite = new DatabaseSync(":memory:");
  sqlite.exec(readFileSync(new URL("../migrations/0004_runtime_ownership_candidate.sql", import.meta.url), "utf8"));
  sqlite.exec(readFileSync(new URL("../migrations/0006_runtime_ownership_source.sql", import.meta.url), "utf8"));
  const insert = sqlite.prepare("INSERT INTO runtime_ownership_candidate(bot,owner_zone,epoch,phase) VALUES(?, 'pizza', 1, 'active')");
  insert.run(bot); insert.run(peer);
  const db = { prepare: (sql) => ({ bind: (...params) => ({ first: async () => sqlite.prepare(sql).get(...params) ?? null }) }) };
  return { sqlite, db };
}

test("ownership changes compare bot, owner, epoch, phase and operation", async () => {
  const { sqlite, db } = fixture();
  try {
    const [first, competing] = await Promise.all([
      beginFence(db, bot, "pizza", "pasta", 1, id),
      beginFence(db, bot, "pizza", "sushi", 1, "b".repeat(32)),
    ]);
    assert.equal(first.phase, "fencing");
    assert.equal(first.epoch, 2);
    assert.equal(competing, null);
    assert.equal(await abortFence(db, bot, "pizza", "pasta", 2, id), null);
    assert.equal(await confirmFence(db, bot, "pizza", "pasta", 1, id), null);
    assert.equal(await confirmFence(db, bot, "pizza", "pasta", 2, "b".repeat(32)), null);
    assert.equal((await confirmFence(db, bot, "pizza", "pasta", 2, id)).phase, "fenced");
    assert.equal((await readOwnership(db, bot)).phase, "fenced");
    assert.equal(await beginFence(db, bot, "pizza", "sushi", 1, "c".repeat(32)), null);
    assert.equal((await readOwnership(db, peer)).owner_zone, "pizza");
  } finally { sqlite.close(); }
});

test("an aborted fenced handoff advances the epoch and cannot activate later", async () => {
  const { sqlite, db } = fixture();
  try {
    await beginFence(db, bot, "pizza", "pasta", 1, id);
    await confirmFence(db, bot, "pizza", "pasta", 2, id);
    sqlite.prepare("UPDATE runtime_ownership_candidate SET last_source_zone='sushi' WHERE bot=?").run(bot);
    const result = await abortFence(db, bot, "pizza", "pasta", 2, id);
    assert.equal(result.phase, "active");
    assert.equal(result.owner_zone, "pizza");
    assert.equal(result.epoch, 3);
    assert.equal(result.last_operation_id, id);
    assert.equal(sqlite.prepare("SELECT last_source_zone FROM runtime_ownership_candidate WHERE bot=?").get(bot).last_source_zone, null);
    assert.equal(await abortFence(db, bot, "pizza", "pasta", 2, id), null);
  } finally { sqlite.close(); }
});

test("verified proof transitions bind zone, bot, operation and epoch", async () => {
  const { sqlite, db } = fixture();
  const sourceKey = new Uint8Array(32).fill(1), targetKey = new Uint8Array(32).fill(2);
  const keyForZone = async (zone) => zone === "pizza" ? sourceKey : zone === "pasta" ? targetKey : null;
  const proof = { bot, source: "pizza", target: "pasta", epoch: 2, operation: id,
    kind: "source_fenced", evidence: "f".repeat(64) };
  try {
    await beginFence(db, bot, "pizza", "pasta", 1, id);
    const signature = await signFenceProof(proof, sourceKey);
    await assert.rejects(applyOwnershipProof(db, { ...proof, source: "../../bad" }, signature,
      async () => { throw new Error("must not look up an invalid zone"); }, async () => true), /Invalid ownership proof/);
    await assert.rejects(applyOwnershipProof(db, proof, signature, async () => targetKey, async () => true));
    assert.equal((await readOwnership(db, bot)).phase, "fencing");
    await assert.rejects(applyOwnershipProof(db, proof, signature, keyForZone), /Unverified ownership evidence/);
    await assert.rejects(applyOwnershipProof(db, proof, signature, keyForZone, async () => false), /Unverified ownership evidence/);
    assert.equal((await readOwnership(db, bot)).phase, "fencing");
    assert.equal((await applyOwnershipProof(db, proof, signature, keyForZone, async () => true)).phase, "fenced");
    const ready = { ...proof, kind: "target_ready" };
    const readySignature = await signFenceProof(ready, targetKey);
    await assert.rejects(applyOwnershipProof(db, ready, readySignature, keyForZone, async () => true), /Invalid ownership proof type/);
    const fenced = { ...proof, kind: "target_fenced" };
    await assert.rejects(applyOwnershipProof(db, fenced, await signFenceProof(fenced, sourceKey), keyForZone, async () => true));
    const fencedSignature = await signFenceProof(fenced, targetKey);
    await assert.rejects(applyOwnershipProof(db, { ...fenced, bot: peer }, fencedSignature, keyForZone, async () => true));
    assert.equal((await applyOwnershipProof(db, fenced, fencedSignature, keyForZone, async () => true)).owner_zone, "pizza");
    assert.equal(await applyOwnershipProof(db, fenced, fencedSignature, keyForZone, async () => true), null);
    assert.equal((await readOwnership(db, peer)).owner_zone, "pizza");
  } finally { sqlite.close(); }
});

test("invalid identities cannot modify ownership", async () => {
  const { sqlite, db } = fixture();
  try {
    for (const [subject, owner, target, epoch, operation] of [
      ["0", "pizza", "pasta", 1, id], [bot, "pizza", "pizza", 1, id],
      [bot, "pizza", "pasta", Number.MAX_SAFE_INTEGER, id], [bot, "pizza", "pasta", 1, "x"],
      [bot, "pizza", "pasta", Number.MAX_SAFE_INTEGER - 1, id],
    ]) await assert.rejects(beginFence(db, subject, owner, target, epoch, operation));
    assert.equal((await readOwnership(db, bot)).phase, "active");
  } finally { sqlite.close(); }
});

test("concurrent independent database connections admit only one fence", { timeout: 15000 }, async () => {
  const dir = mkdtempSync(join(tmpdir(), "t4panel-ownership-"));
  const database = join(dir, "state.sqlite");
  const sqlite = new DatabaseSync(database);
  let workers = [];
  try {
    sqlite.exec(readFileSync(new URL("../migrations/0004_runtime_ownership_candidate.sql", import.meta.url), "utf8"));
    sqlite.exec(readFileSync(new URL("../migrations/0006_runtime_ownership_source.sql", import.meta.url), "utf8"));
    sqlite.prepare("INSERT INTO runtime_ownership_candidate(bot,owner_zone,epoch,phase) VALUES(?, 'pizza', 1, 'active')").run(bot);
    const barrier = new SharedArrayBuffer(4);
    workers = ["pasta", "sushi"].map((target, index) => new Worker(new URL("../fixtures/ownership-worker.cjs", import.meta.url), {
      workerData: { database, barrier, target, id: (index ? "b" : "a").repeat(32),
        module: new URL("../dist/runtime-ownership-candidate.js", import.meta.url).href },
    }));
    const launch = workers.map((worker) => new Promise((resolve, reject) => {
      worker.on("error", reject);
      worker.on("message", (message) => {
        if (message.ready) { resolve(); return; }
        if (message.error) reject(new Error(message.error));
      });
    }));
    const results = workers.map((worker) => new Promise((resolve, reject) => {
      worker.on("error", reject);
      worker.on("message", (message) => {
        if (message.error) reject(new Error(message.error));
        else if (Object.hasOwn(message, "result")) resolve(message.result);
      });
    }));
    await Promise.all(launch);
    Atomics.store(new Int32Array(barrier), 0, 1);
    Atomics.notify(new Int32Array(barrier), 0);
    const values = await Promise.all(results);
    assert.equal(values.filter(Boolean).length, 1);
    assert.equal(sqlite.prepare("SELECT phase,epoch FROM runtime_ownership_candidate WHERE bot=?").get(bot).epoch, 2);
  } finally {
    await Promise.all(workers.map((worker) => worker.terminate()));
    sqlite.close();
    rmSync(dir, { recursive: true, force: true });
  }
});
