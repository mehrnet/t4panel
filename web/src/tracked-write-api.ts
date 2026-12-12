import { freshSession, zoneRequest, type Result } from "./api";

export type TrackedWrite = {
  botId: string; operationId: string; status: "unconfirmed" | "completed" | "indeterminate";
  affectedRows: number | null;
};
export type TrackedCellEdit = {
  table: string; column: string; key: string; expected: string | null; value: string | null;
};
export type TrackedBatchDelete = { table: string; rows: Record<string, string | null>[] };
type History = { botId: string; operationIds: string[]; limit: number };
type Capabilities = { botId: string; available: boolean; cellAvailable?: boolean; batchAvailable?: boolean; importAvailable?: boolean; rowAvailable?: boolean };
export const trackedWriteAttempt = "t4panel:tracked-write-attempt";

async function attempted<T>(botId: string, send: () => Promise<Result<T>>): Promise<Result<T>> {
  try { return await send(); }
  finally { window.dispatchEvent(new CustomEvent(trackedWriteAttempt, { detail: botId })); }
}

export async function trackedWriteCapabilities(botId: string): Promise<Result<Capabilities>> {
  const session = await freshSession(botId); if (!session.ok) return session;
  const result = await zoneRequest<Capabilities>(session.data, `${session.data.zoneEndpoint}/v1/database/${botId}/writes`, {
    headers: { Authorization: "Bearer " + session.data.accessToken }, signal: AbortSignal.timeout(8000),
  });
  return result.ok && (result.data?.botId !== botId || typeof result.data.available !== "boolean" ||
    (result.data.cellAvailable !== undefined && typeof result.data.cellAvailable !== "boolean") ||
    (result.data.batchAvailable !== undefined && typeof result.data.batchAvailable !== "boolean") ||
    (result.data.importAvailable !== undefined && typeof result.data.importAvailable !== "boolean") ||
    (result.data.rowAvailable !== undefined && typeof result.data.rowAvailable !== "boolean") ||
    ((result.data.cellAvailable === true || result.data.batchAvailable === true || result.data.importAvailable === true || result.data.rowAvailable === true) && !result.data.available))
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
  const result = await attempted(botId, () => zoneRequest<TrackedWrite>(session.data, `${session.data.zoneEndpoint}/v1/database/${botId}/writes`, {
    method: "POST", headers: { Authorization: "Bearer " + session.data.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify({ operationId, sql, confirmWrite: true }), signal: AbortSignal.timeout(15000),
  }));
  return verified(result, botId, operationId);
}

export async function submitTrackedCell(botId: string, operationId: string, edit: TrackedCellEdit): Promise<Result<TrackedWrite>> {
  const session = await freshSession(botId); if (!session.ok) return session;
  const result = await attempted(botId, () => zoneRequest<TrackedWrite>(session.data, `${session.data.zoneEndpoint}/v1/database/${botId}/writes/cell`, {
    method: "POST", headers: { Authorization: "Bearer " + session.data.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify({ operationId, edit }), signal: AbortSignal.timeout(15000),
  }));
  return verified(result, botId, operationId);
}

export async function submitTrackedBatch(botId: string, operationId: string, batch: TrackedBatchDelete): Promise<Result<TrackedWrite>> {
  const session = await freshSession(botId); if (!session.ok) return session;
  const result = await attempted(botId, () => zoneRequest<TrackedWrite>(session.data, `${session.data.zoneEndpoint}/v1/database/${botId}/writes/batch-delete`, {
    method: "POST", headers: { Authorization: "Bearer " + session.data.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify({ operationId, batch, confirmDelete: true }), signal: AbortSignal.timeout(15000),
  }));
  return verified(result, botId, operationId);
}

export async function submitTrackedImport(botId: string, operationId: string, table: string, sql: string): Promise<Result<TrackedWrite>> {
  const session = await freshSession(botId); if (!session.ok) return session;
  const result = await attempted(botId, () => zoneRequest<TrackedWrite>(session.data, `${session.data.zoneEndpoint}/v1/database/${botId}/writes/table-import`, {
    method: "POST", headers: { Authorization: "Bearer " + session.data.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify({ operationId, table, sql, confirmImport: true }), signal: AbortSignal.timeout(35000),
  }));
  return verified(result, botId, operationId);
}

export async function readTrackedWrite(botId: string, operationId: string): Promise<Result<TrackedWrite>> {
  const session = await freshSession(botId); if (!session.ok) return session;
  const result = await zoneRequest<TrackedWrite>(session.data, `${session.data.zoneEndpoint}/v1/database/${botId}/writes/${operationId}`, {
    headers: { Authorization: "Bearer " + session.data.accessToken }, signal: AbortSignal.timeout(8000),
  });
  return verified(result, botId, operationId);
}

export async function readTrackedHistory(botId: string): Promise<Result<History>> {
  const session = await freshSession(botId); if (!session.ok) return session;
  const result = await zoneRequest<History>(session.data, `${session.data.zoneEndpoint}/v1/database/${botId}/writes/history`, {
    headers: { Authorization: "Bearer " + session.data.accessToken }, signal: AbortSignal.timeout(8000),
  });
  if (!result.ok) return result;
  const data = result.data, ids = data?.operationIds;
  return data?.botId === botId && Number.isSafeInteger(data.limit) && data.limit > 0 && data.limit <= 4096 &&
    Array.isArray(ids) && ids.length <= data.limit &&
    ids.every((id) => typeof id === "string" && /^[0-9a-f]{32}$/.test(id)) && new Set(ids).size === ids.length
    ? result : { ok: false, status: 502 };
}
