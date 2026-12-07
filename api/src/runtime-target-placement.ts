/** Signed target metadata for the isolated ownership handoff candidate. */
export type TargetPlacement = {
  bot: string; zone: string; domain: string; packageKey: string; packageVersion: string; runtimeEvidence: string;
};
const fields = ["bot", "zone", "domain", "packageKey", "packageVersion", "runtimeEvidence"] as const;
const label = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;
const part = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;

export async function targetPlacementDigest(placement: TargetPlacement): Promise<string> {
  if (!placement || typeof placement !== "object") throw new Error("Invalid target placement");
  placement = Object.freeze({ ...placement });
  if (Object.keys(placement).length !== fields.length || fields.some((name) => !Object.hasOwn(placement, name))
      || typeof placement.bot !== "string" || !/^[1-9][0-9]{0,19}$/.test(placement.bot)
      || typeof placement.zone !== "string" || !/^[a-z0-9][a-z0-9-]{0,62}$/.test(placement.zone)
      || typeof placement.domain !== "string" || placement.domain.length > 253
      || placement.domain !== placement.domain.toLowerCase()) throw new Error("Invalid target placement");
  const labels = placement.domain.split(".");
  if (labels.length < 2 || labels.some((value) => !label.test(value)) || !/[a-z]/.test(labels.at(-1) ?? "")
      || typeof placement.packageKey !== "string" || typeof placement.packageVersion !== "string"
      || Boolean(placement.packageKey) !== Boolean(placement.packageVersion)
      || (placement.packageKey !== "" && (!part.test(placement.packageKey) || !part.test(placement.packageVersion)))
      || typeof placement.runtimeEvidence !== "string" || !/^[0-9a-f]{64}$/.test(placement.runtimeEvidence)) {
    throw new Error("Invalid target placement");
  }
  const bytes = new TextEncoder().encode(JSON.stringify(["t4panel-target-placement-v1", ...fields.map((key) => placement[key])]));
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}
