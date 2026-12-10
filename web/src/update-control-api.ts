import { freshSession, type Result } from "./api";
import { request } from "./http";

export type UncertainUpdate = { updateId: string; startedAt: number; legacyRedelivery?: true };
export type UnverifiedReceipt = { updateId: string; completedAt: number };
export type UpdateDecision = "retry" | "acknowledge";
export type UpdateStatus = {
  botId: string;
  inbox: { total: number; queued: number; leased: number; uncertain: number; unverifiedReceipts?: number; legacyFallbacks?: number };
  worker: { state: string; updatedAt: number | null; lastSuccessMs?: number; lastSuccessAt?: number };
};
type UpdateList = { botId: string; uncertain: UncertainUpdate[]; unverifiedReceipts?: UnverifiedReceipt[]; limitedTo: 100 };
type Resolution = { botId: string; updateId: string; decision: UpdateDecision };

const validBot = (value: string) => /^[1-9][0-9]{0,19}$/.test(value);
const validUpdate = (value: unknown): value is string => typeof value === "string"
  && /^(0|[1-9][0-9]{0,18})$/.test(value)
  && (value.length < 19 || value <= "9223372036854775807");
const record = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);
const timestamp = (value: unknown): value is number => typeof value === "number"
  && Number.isSafeInteger(value) && value >= 0 && value <= 8_640_000_000;
const workerStates = new Set(["starting", "running", "succeeded", "idle", "waiting", "stopped", "busy",
  "retryable", "configuration_error", "uncertain", "blocked_uncertain", "blocked_inflight", "lease_lost",
  "unavailable", "offline", "unknown"]);

function validList(value: unknown, botId: string): value is UpdateList {
  if (!record(value) || value.botId !== botId || value.limitedTo !== 100
      || !Array.isArray(value.uncertain) || value.uncertain.length > 100) return false;
  const ids = new Set<string>();
  if (!value.uncertain.every((item: unknown) => {
    if (!record(item) || !validUpdate(item.updateId) || ids.has(item.updateId)
        || !timestamp(item.startedAt)
        || (item.legacyRedelivery !== undefined && item.legacyRedelivery !== true)) return false;
    ids.add(item.updateId);
    return true;
  })) return false;
  if (value.unverifiedReceipts === undefined) return true;
  if (!Array.isArray(value.unverifiedReceipts) || value.unverifiedReceipts.length + ids.size > 100) return false;
  return value.unverifiedReceipts.every((item: unknown) => {
    if (!record(item) || !validUpdate(item.updateId) || ids.has(item.updateId) || !timestamp(item.completedAt)) return false;
    ids.add(item.updateId);
    return true;
  });
}

function validStatus(value: unknown, botId: string): value is UpdateStatus {
  if (!record(value) || value.botId !== botId || !record(value.inbox) || !record(value.worker)) return false;
  const { total, queued, leased, uncertain, unverifiedReceipts, legacyFallbacks } = value.inbox;
  const count = (item: unknown): item is number => typeof item === "number" && Number.isSafeInteger(item) && item >= 0;
  if (!count(total) || !count(queued) || !count(leased) || !count(uncertain)
      || total !== queued + leased || uncertain > leased
      || (unverifiedReceipts !== undefined && !count(unverifiedReceipts))
      || (legacyFallbacks !== undefined && !count(legacyFallbacks))) return false;
  const { state, updatedAt, lastSuccessMs, lastSuccessAt } = value.worker;
  const noTiming = lastSuccessMs === undefined && lastSuccessAt === undefined;
  const timing = count(lastSuccessMs) && lastSuccessMs <= 3_600_000 && timestamp(lastSuccessAt)
    && timestamp(updatedAt) && lastSuccessAt <= updatedAt;
  return typeof state === "string" && workerStates.has(state)
    && (state === "unknown" ? updatedAt === null && noTiming : timestamp(updatedAt) && (noTiming || timing));
}

async function updateRequest(botId: string, path: "uncertain" | "status", resolution?: { updateId: string; decision: UpdateDecision }) {
  if (!validBot(botId) || (resolution && (!validUpdate(resolution.updateId)
      || !["retry", "acknowledge"].includes(resolution.decision)))) return { ok: false, status: 400 } as const;
  const session = await freshSession(botId);
  if (!session.ok) return session;
  if (session.data.botId !== botId) return { ok: false, status: 401 } as const;
  return request<unknown>(`${session.data.zoneEndpoint}/v1/php/${botId}/updates/${path}`, {
    method: resolution ? "POST" : "GET",
    headers: { Authorization: "Bearer " + session.data.accessToken, ...(resolution && { "Content-Type": "application/json" }) },
    body: resolution ? JSON.stringify(resolution) : undefined,
    signal: AbortSignal.timeout(45000),
  });
}

export async function listUncertainUpdates(botId: string): Promise<Result<UpdateList>> {
  const result = await updateRequest(botId, "uncertain");
  if (!result.ok) return result;
  return validList(result.data, botId) ? { ok: true, data: result.data } : { ok: false, status: 502 };
}

export async function getUpdateStatus(botId: string): Promise<Result<UpdateStatus>> {
  const result = await updateRequest(botId, "status");
  if (!result.ok) return result;
  return validStatus(result.data, botId) ? { ok: true, data: result.data } : { ok: false, status: 502 };
}

export async function resolveUncertainUpdate(
  botId: string, updateId: string, decision: UpdateDecision,
): Promise<Result<Resolution>> {
  const result = await updateRequest(botId, "uncertain", { updateId, decision });
  if (!result.ok) return result;
  const data = result.data;
  return record(data) && data.botId === botId && data.updateId === updateId && data.decision === decision
    ? { ok: true, data: { botId, updateId, decision } } : { ok: false, status: 502 };
}
