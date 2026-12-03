import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import test from "node:test";
import { signFenceProof, verifyFenceProof } from "../dist/runtime-ownership-proof.js";
import { applyOwnershipProof } from "../dist/runtime-ownership-verified.js";

const proof = { bot: "8863203143", source: "pizza", target: "pasta", epoch: 2,
  operation: "a".repeat(32), kind: "source_fenced", evidence: "b".repeat(64) };
const key = new Uint8Array(32).fill(7);

test("proof authentication binds every handoff field and the zone key", async () => {
  const signature = await signFenceProof(proof, key);
  assert.equal(await verifyFenceProof(proof, signature, key), true);
  for (const change of [{ bot: "8973044179" }, { source: "sushi" }, { target: "sushi" },
    { epoch: 3 }, { operation: "c".repeat(32) }, { kind: "target_ready" }, { evidence: "d".repeat(64) }]) {
    assert.equal(await verifyFenceProof({ ...proof, ...change }, signature, key), false);
  }
  assert.equal(await verifyFenceProof(proof, signature, new Uint8Array(32).fill(8)), false);
  assert.equal(await verifyFenceProof(proof, "bad", key), false);
  await assert.rejects(signFenceProof({ ...proof, extra: true }, key));
  await assert.rejects(signFenceProof({ ...proof, epoch: 1.5 }, key));
  await assert.rejects(signFenceProof(proof, new Uint8Array(16)));
});

test("verifies a fenced source attestation produced by the Python agent", async () => {
  const script = fileURLToPath(new URL("../../scripts/test-migration-attestation.py", import.meta.url));
  const result = JSON.parse(execFileSync("python3", [script, "--json"], { encoding: "utf8", timeout: 10000 }));
  assert.equal(await verifyFenceProof(result.proof, result.signature, new Uint8Array(32).fill(107)), true);
  await assert.rejects(applyOwnershipProof({ prepare: () => { throw new Error("must not touch database"); } },
    result.proof, result.signature, async () => new Uint8Array(32).fill(107), async () => true));
  assert.equal(await verifyFenceProof({ ...result.proof, target: "sushi" }, result.signature,
    new Uint8Array(32).fill(107)), false);
});
