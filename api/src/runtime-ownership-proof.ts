/** Authentication primitive for a future zone handoff; not an agent or endpoint. */
export type FenceProof = {
  bot: string; source: string; target: string; epoch: number; operation: string;
  kind: "source_fenced" | "source_runtime_stopped" | "target_ready" | "target_running" | "target_fenced"; evidence: string;
};
const fields = ["bot", "source", "target", "epoch", "operation", "kind", "evidence"] as const;
const zone = /^[a-z0-9][a-z0-9-]{0,62}$/;
const hex = /^[0-9a-f]{64}$/;

function encode(proof: FenceProof): Uint8Array<ArrayBuffer> {
  if (!proof || typeof proof !== "object" || Object.keys(proof).length !== fields.length
      || fields.some((key) => !Object.hasOwn(proof, key))
      || typeof proof.bot !== "string" || !/^[1-9][0-9]{0,19}$/.test(proof.bot)
      || typeof proof.source !== "string" || !zone.test(proof.source)
      || typeof proof.target !== "string" || !zone.test(proof.target) || proof.source === proof.target
      || !Number.isSafeInteger(proof.epoch) || proof.epoch < 1
      || typeof proof.operation !== "string" || !/^[0-9a-f]{32}$/.test(proof.operation)
      || !["source_fenced", "source_runtime_stopped", "target_ready", "target_running", "target_fenced"].includes(proof.kind)
      || typeof proof.evidence !== "string" || !hex.test(proof.evidence)) {
    throw new Error("Invalid ownership proof");
  }
  return new TextEncoder().encode(JSON.stringify(["t4panel-ownership-proof-v1", ...fields.map((key) => proof[key])]));
}
export function validateFenceProof(proof: FenceProof): void { encode(proof); }
async function keyFor(secret: Uint8Array, usage: KeyUsage): Promise<CryptoKey> {
  if (!(secret instanceof Uint8Array) || secret.length < 32 || secret.length > 64) throw new Error("Invalid proof key");
  return crypto.subtle.importKey("raw", new Uint8Array(secret), { name: "HMAC", hash: "SHA-256" }, false, [usage]);
}
export async function signFenceProof(proof: FenceProof, secret: Uint8Array): Promise<string> {
  const bytes = await crypto.subtle.sign("HMAC", await keyFor(secret, "sign"), encode(proof));
  return Array.from(new Uint8Array(bytes), (byte) => byte.toString(16).padStart(2, "0")).join("");
}
export async function verifyFenceProof(proof: FenceProof, signature: string, secret: Uint8Array): Promise<boolean> {
  if (typeof signature !== "string" || !hex.test(signature)) return false;
  const bytes = Uint8Array.from(signature.match(/../g) ?? [], (byte) => parseInt(byte, 16));
  return crypto.subtle.verify("HMAC", await keyFor(secret, "verify"), bytes, encode(proof));
}
