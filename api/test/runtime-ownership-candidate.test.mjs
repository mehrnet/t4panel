import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import { abortFence, activateTarget, beginFence, confirmFence, readOwnership } from "../dist/runtime-ownership-candidate.js";

const bot = "8863203143", peer = "8973044179", id = "a".repeat(32);
function fixture() {
  const sqlite = new DatabaseSync(":memory:");
  sqlite.exec(readFileSync(new URL("../migrations/0004_runtime_ownership_candidate.sql", import.meta.url), "utf8"));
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
    assert.equal(await activateTarget(db, bot, "pizza", "pasta", 2, id), null);
    assert.equal(await abortFence(db, bot, "pizza", "pasta", 2, id), null);
    assert.equal(await confirmFence(db, bot, "pizza", "pasta", 1, id), null);
    assert.equal(await confirmFence(db, bot, "pizza", "pasta", 2, "b".repeat(32)), null);
    assert.equal((await confirmFence(db, bot, "pizza", "pasta", 2, id)).phase, "fenced");
    const result = await activateTarget(db, bot, "pizza", "pasta", 2, id);
    assert.equal(result.owner_zone, "pasta");
    assert.equal(result.epoch, 3);
    assert.equal(result.last_operation_id, id);
    assert.deepEqual(await readOwnership(db, bot), result);
    assert.equal(await activateTarget(db, bot, "pizza", "pasta", 2, id), null);
    assert.equal(await beginFence(db, bot, "pizza", "sushi", 1, "c".repeat(32)), null);
    assert.equal(await beginFence(db, bot, "pasta", "sushi", 3, id), null);
    assert.equal((await readOwnership(db, peer)).owner_zone, "pizza");
  } finally { sqlite.close(); }
});

test("an aborted fenced handoff advances the epoch and cannot activate later", async () => {
  const { sqlite, db } = fixture();
  try {
    await beginFence(db, bot, "pizza", "pasta", 1, id);
    await confirmFence(db, bot, "pizza", "pasta", 2, id);
    const result = await abortFence(db, bot, "pizza", "pasta", 2, id);
    assert.equal(result.phase, "active");
    assert.equal(result.owner_zone, "pizza");
    assert.equal(result.epoch, 3);
    assert.equal(result.last_operation_id, id);
    assert.equal(await activateTarget(db, bot, "pizza", "pasta", 2, id), null);
    assert.equal(await abortFence(db, bot, "pizza", "pasta", 2, id), null);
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
