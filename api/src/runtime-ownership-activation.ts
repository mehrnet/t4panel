/** Proof-bound target activation candidate; no live endpoint calls this helper. */
import type { OwnershipDatabase } from "./runtime-ownership-candidate.js";
import { validateFenceProof, verifyFenceProof, type FenceProof } from "./runtime-ownership-proof.js";

type Activation = { bot: string; zone: string; status: string };

export async function confirmTargetActive(db: OwnershipDatabase, candidate: FenceProof, signature: string,
  trustedZoneKey: (zone: string) => Promise<Uint8Array | null>,
  verifyEvidence: (proof: Readonly<FenceProof>) => Promise<boolean>): Promise<Activation | null> {
  const proof = Object.freeze({ ...candidate });
  validateFenceProof(proof);
  if (proof.kind !== "target_running") throw new Error("Target running proof required");
  const key = await trustedZoneKey(proof.target);
  if (!key || !await verifyFenceProof(proof, signature, key)) throw new Error("Unverified ownership proof");
  if (typeof verifyEvidence !== "function" || await verifyEvidence(proof) !== true) {
    throw new Error("Unverified target activation");
  }
  return db.prepare(`UPDATE bot_placements SET status='live' WHERE bot=? AND zone=?
    AND status IN ('fenced', 'live') AND EXISTS
    (SELECT 1 FROM runtime_ownership_candidate WHERE bot=? AND owner_zone=? AND epoch=? AND phase='active'
     AND last_source_zone=? AND last_operation_id=? AND target_zone IS NULL AND operation_id IS NULL)
    RETURNING bot,zone,status`)
    .bind(proof.bot, proof.target, proof.bot, proof.target, proof.epoch, proof.source, proof.operation)
    .first<Activation>();
}
