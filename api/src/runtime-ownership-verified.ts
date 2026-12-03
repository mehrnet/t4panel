/** Isolated proof-bound CAS helpers; key lookup and physical fencing are external. */
import { abortFence, activateTarget, confirmFence, type OwnershipDatabase } from "./runtime-ownership-candidate.js";
import { validateFenceProof, verifyFenceProof, type FenceProof } from "./runtime-ownership-proof.js";

export async function applyOwnershipProof(db: OwnershipDatabase, candidate: FenceProof,
  signature: string, trustedZoneKey: (zone: string) => Promise<Uint8Array | null>) {
  // Keep the verified fields stable across asynchronous cryptographic work.
  const proof = Object.freeze({ ...candidate });
  validateFenceProof(proof);
  if (!["source_fenced", "target_ready", "target_fenced"].includes(proof.kind)) {
    throw new Error("Invalid ownership proof type");
  }
  const issuer = proof.kind === "source_fenced" ? proof.source : proof.target;
  const key = await trustedZoneKey(issuer);
  if (!key || !await verifyFenceProof(proof, signature, key)) throw new Error("Unverified ownership proof");
  switch (proof.kind) {
    case "source_fenced":
      return confirmFence(db, proof.bot, proof.source, proof.target, proof.epoch, proof.operation);
    case "target_ready":
      return activateTarget(db, proof.bot, proof.source, proof.target, proof.epoch, proof.operation);
    case "target_fenced":
      return abortFence(db, proof.bot, proof.source, proof.target, proof.epoch, proof.operation);
  }
}
