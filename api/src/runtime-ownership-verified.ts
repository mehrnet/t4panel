/** Isolated proof-bound CAS helpers; key lookup and physical fencing are external. */
import { abortFence, activateTarget, confirmFence, type OwnershipDatabase } from "./runtime-ownership-candidate.js";
import { verifyFenceProof, type FenceProof } from "./runtime-ownership-proof.js";

export async function applyOwnershipProof(db: OwnershipDatabase, candidate: FenceProof,
  signature: string, trustedZoneKey: Uint8Array) {
  // Keep the verified fields stable across asynchronous cryptographic work.
  const proof = Object.freeze({ ...candidate });
  if (!await verifyFenceProof(proof, signature, trustedZoneKey)) throw new Error("Unverified ownership proof");
  switch (proof.kind) {
    case "source_fenced":
      return confirmFence(db, proof.bot, proof.source, proof.target, proof.epoch, proof.operation);
    case "target_ready":
      return activateTarget(db, proof.bot, proof.source, proof.target, proof.epoch, proof.operation);
    case "target_fenced":
      return abortFence(db, proof.bot, proof.source, proof.target, proof.epoch, proof.operation);
  }
}
