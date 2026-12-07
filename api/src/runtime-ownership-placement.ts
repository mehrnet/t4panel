/** Isolated atomic ownership/placement candidate; not connected to a live endpoint. */
import { validateFenceProof, verifyFenceProof, type FenceProof } from "./runtime-ownership-proof.js";
import { targetPlacementDigest, type TargetPlacement } from "./runtime-target-placement.js";

interface Statement { bind(...params: (string | number)[]): Statement }
interface BatchDatabase {
  prepare(query: string): Statement;
  batch(statements: Statement[]): Promise<{ success: boolean; results?: unknown[] }[]>;
}

/** A thrown batch result may be ambiguous; inspect the operation before retrying. */
export async function activatePlacement(db: BatchDatabase, candidate: FenceProof, signature: string,
  candidatePlacement: TargetPlacement,
  trustedZoneKey: (zone: string) => Promise<Uint8Array | null>,
  verifyEvidence: (proof: Readonly<FenceProof>, placement: Readonly<TargetPlacement>) => Promise<boolean>) {
  const proof = Object.freeze({ ...candidate });
  const placement = Object.freeze({ ...candidatePlacement });
  validateFenceProof(proof);
  if (proof.kind !== "target_ready") throw new Error("Target readiness proof required");
  if (placement.bot !== proof.bot || placement.zone !== proof.target
      || await targetPlacementDigest(placement) !== proof.evidence) throw new Error("Unverified target placement");
  const key = await trustedZoneKey(proof.target);
  if (!key || !await verifyFenceProof(proof, signature, key)) throw new Error("Unverified ownership proof");
  if (typeof verifyEvidence !== "function" || await verifyEvidence(proof, placement) !== true) {
    throw new Error("Unverified target evidence");
  }
  const { bot, source, target, epoch, operation } = proof;
  if (epoch >= Number.MAX_SAFE_INTEGER) throw new Error("Ownership epoch exhausted");
  const match = [bot, source, target, epoch, operation] as const;
  const results = await db.batch([
    db.prepare(`UPDATE bot_placements SET zone=?, domain=?, package_key=?, package_version=?,
      status='fenced', source_updated_at=NULL WHERE bot=? AND zone=?
      AND NOT EXISTS (SELECT 1 FROM bot_placements AS other WHERE other.bot<>?
        AND lower(rtrim(trim(other.domain), '.'))=?) AND EXISTS
      (SELECT 1 FROM runtime_ownership_candidate WHERE bot=? AND owner_zone=? AND target_zone=?
       AND epoch=? AND operation_id=? AND phase='fenced')`)
      .bind(target, placement.domain, placement.packageKey, placement.packageVersion,
        bot, source, bot, placement.domain, ...match),
    db.prepare(`UPDATE runtime_ownership_candidate SET last_source_zone=owner_zone, owner_zone=target_zone, phase='active',
      target_zone=NULL, last_operation_id=operation_id, operation_id=NULL, epoch=epoch+1
      WHERE changes()=1 AND bot=? AND owner_zone=? AND target_zone=? AND epoch=?
      AND operation_id=? AND phase='fenced'`).bind(...match),
    db.prepare("INSERT INTO runtime_ownership_batch_guard(valid) VALUES (CASE WHEN changes()=1 THEN 1 ELSE 0 END)"),
    db.prepare("DELETE FROM runtime_ownership_batch_guard"),
    db.prepare(`SELECT bot,owner_zone,epoch,phase,last_operation_id FROM runtime_ownership_candidate
      WHERE bot=? AND owner_zone=? AND phase='active' AND last_operation_id=?`).bind(bot, target, operation),
  ]);
  const rows = results[4]?.results;
  if (results.length !== 5 || results.some((result) => !result.success) || !Array.isArray(rows) || rows.length !== 1) {
    throw new Error("Ownership activation result is uncertain; inspect the operation");
  }
  return rows[0];
}
