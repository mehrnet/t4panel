import { freshSession, type Result } from "./api";
import { request } from "./http";

export type UncertainUpdate = { updateId: string; startedAt: number };
export type UpdateDecision = "retry" | "acknowledge";
export type UpdateStatus = {
  botId: string;
  inbox: { total: number; queued: number; leased: number; uncertain: number };
  worker: { state: string; updatedAt: number | null };
};
type UpdateList = { botId: string; uncertain: UncertainUpdate[]; limitedTo: 100 };
type Resolution = { botId: string; updateId: string; decision: UpdateDecision };

const validBot = (value: string) => /^[1-9][0-9]{0,19}$/.test(value);
const validUpdate = (value: unknown): value is string => typeof value === "string"
  && /^(0|[1-9][0-9]{0,18})$/.test(value)
  && (value.length < 19 || value <= "9223372036854775807");
const record = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);
const workerStates = new Set(["starting", "running", "succeeded", "idle", "waiting", "stopped", "busy",
  "retryable", "configuration_error", "uncertain", "blocked_uncertain", "blocked_inflight", "lease_lost",
  "unavailable", "offline", "unknown"]);

function validList(value: unknown, botId: string): value is UpdateList {
  if (!record(value) || value.botId !== botId || value.limitedTo !== 100
      || !Array.isArray(value.uncertain) || value.uncertain.length > 100) return false;
  const ids = new Set<string>();
  return value.uncertain.every((item: unknown) => {
    if (!record(item) || !validUpdate(item.updateId) || ids.has(item.updateId)
        || typeof item.startedAt !== "number" || !Number.isSafeInteger(item.startedAt)
        || item.startedAt < 0 || item.startedAt > 8640000000000) return false;
    ids.add(item.updateId);
    return true;
  });
}

function validStatus(value: unknown, botId: string): value is UpdateStatus {
  if (!record(value) || value.botId !== botId || !record(value.inbox) || !record(value.worker)) return false;
  const { total, queued, leased, uncertain } = value.inbox;
  const count = (item: unknown): item is number => typeof item === "number" && Number.isSafeInteger(item) && item >= 0;
  if (!count(total) || !count(queued) || !count(leased) || !count(uncertain)
      || total !== queued + leased || uncertain > leased) return false;
  const { state, updatedAt } = value.worker;
  return typeof state === "string" && workerStates.has(state)
    && (state === "unknown" ? updatedAt === null : count(updatedAt) && updatedAt <= 8640000000000);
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
