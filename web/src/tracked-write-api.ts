import { freshSession, type Result } from "./api";
import { request } from "./http";

export type TrackedWrite = {
  botId: string; operationId: string; status: "unconfirmed" | "completed" | "indeterminate";
  affectedRows: number | null;
};
export type TrackedCellEdit = {
  table: string; column: string; key: string; expected: string | null; value: string | null;
};

export async function trackedWriteCapabilities(botId: string): Promise<Result<{ botId: string; available: boolean; cellAvailable?: boolean }>> {
  const session = await freshSession(botId); if (!session.ok) return session;
  const result = await request<{ botId: string; available: boolean; cellAvailable?: boolean }>(`${session.data.zoneEndpoint}/v1/database/${botId}/writes`, {
    headers: { Authorization: "Bearer " + session.data.accessToken }, signal: AbortSignal.timeout(8000),
  });
  return result.ok && (result.data?.botId !== botId || typeof result.data.available !== "boolean" ||
    (result.data.cellAvailable !== undefined && typeof result.data.cellAvailable !== "boolean") ||
    (result.data.cellAvailable === true && !result.data.available))
    ? { ok: false, status: 502 } : result;
}

function verified(result: Result<TrackedWrite>, botId: string, operationId: string): Result<TrackedWrite> {
  if (!result.ok) return result;
  const data = result.data;
  if (!data || data.botId !== botId || data.operationId !== operationId ||
      !["unconfirmed", "completed", "indeterminate"].includes(data.status) ||
      (data.status === "completed" ? !Number.isSafeInteger(data.affectedRows) || data.affectedRows! < 0 : data.affectedRows !== null)) {
    return { ok: false, status: 502 };
  }
  return result;
}

export async function submitTrackedWrite(botId: string, operationId: string, sql: string): Promise<Result<TrackedWrite>> {
  const session = await freshSession(botId); if (!session.ok) return session;
  const result = await request<TrackedWrite>(`${session.data.zoneEndpoint}/v1/database/${botId}/writes`, {
    method: "POST", headers: { Authorization: "Bearer " + session.data.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify({ operationId, sql, confirmWrite: true }), signal: AbortSignal.timeout(15000),
  });
  return verified(result, botId, operationId);
}

export async function submitTrackedCell(botId: string, operationId: string, edit: TrackedCellEdit): Promise<Result<TrackedWrite>> {
  const session = await freshSession(botId); if (!session.ok) return session;
  const result = await request<TrackedWrite>(`${session.data.zoneEndpoint}/v1/database/${botId}/writes/cell`, {
    method: "POST", headers: { Authorization: "Bearer " + session.data.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify({ operationId, edit }), signal: AbortSignal.timeout(15000),
  });
  return verified(result, botId, operationId);
}

export async function readTrackedWrite(botId: string, operationId: string): Promise<Result<TrackedWrite>> {
  const session = await freshSession(botId); if (!session.ok) return session;
  const result = await request<TrackedWrite>(`${session.data.zoneEndpoint}/v1/database/${botId}/writes/${operationId}`, {
    headers: { Authorization: "Bearer " + session.data.accessToken }, signal: AbortSignal.timeout(8000),
  });
  return verified(result, botId, operationId);
}
