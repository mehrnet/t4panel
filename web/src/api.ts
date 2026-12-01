export type Result<T> = { ok: true; data: T } | { ok: false; status: number; error?: string };
export type ZoneSession = {
  botId: string;
  username?: string;
  zoneId: string;
  zoneEndpoint: string;
  accessToken: string;
  expiresAt: number;
};

import { createSignal } from "solid-js";
import { request } from "./http";

const storageKey = "t4panel.zone-sessions";
const [accounts, setAccounts] = createSignal<ZoneSession[]>([]);
const [activeBot, setActiveBot] = createSignal<string>();
const refreshing = new Map<string, Promise<Result<ZoneSession>>>();
export { accounts };

function validSession(value: ZoneSession | null): value is ZoneSession {
  if (!value || !/^[1-9][0-9]{0,19}$/.test(value.botId) || typeof value.zoneId !== "string" ||
      typeof value.accessToken !== "string" || !Number.isFinite(value.expiresAt)) return false;
  const url = new URL(value.zoneEndpoint);
  return url.protocol === "https:" && url.origin === value.zoneEndpoint;
}

function restoreAccounts() {
  try {
    const stored = JSON.parse(sessionStorage.getItem(storageKey) ?? "null") as {
      accounts?: ZoneSession[]; activeBot?: string;
    } | null;
    const sessions = stored?.accounts?.filter((entry) => {
      try { return validSession(entry) && entry.expiresAt > Date.now(); } catch { return false; }
    }) ?? [];
    setAccounts(sessions);
    const routeBot = location.pathname.split("/")[1];
    setActiveBot(sessions.find((entry) => entry.botId === routeBot)?.botId
      ?? sessions.find((entry) => entry.botId === stored?.activeBot)?.botId ?? sessions[0]?.botId);
  } catch { /* storage unavailable */ }
}
restoreAccounts();

export function currentSession() {
  return accounts().find((entry) => entry.botId === activeBot()) ?? null;
}

function persistSessions() {
  try {
    sessionStorage.setItem(storageKey, JSON.stringify({ accounts: accounts(), activeBot: activeBot() }));
  } catch { /* keep the in-memory sessions */ }
}

export function selectAccount(botId: string) {
  if (!accounts().some((entry) => entry.botId === botId)) return;
  setActiveBot(botId);
  persistSessions();
}

export function removeAccount(botId: string) {
  setAccounts((entries) => entries.filter((entry) => entry.botId !== botId));
  if (activeBot() === botId) setActiveBot(accounts()[0]?.botId);
  persistSessions();
}

function saveSession(value: ZoneSession) {
  setAccounts((entries) => [...entries.filter((entry) => entry.botId !== value.botId), value]);
  persistSessions();
}


export async function signIn(username: string, password: string): Promise<Result<ZoneSession>> {
  const result = await request<ZoneSession>("https://t4panel-api.mehrnet.com/v1/bot-session", {
    method: "POST", headers: { Authorization: `Basic ${btoa(username + ":" + password)}` },
  });
  try {
    if (result.ok && validSession(result.data) && result.data.botId === username) {
      saveSession(result.data);
      selectAccount(result.data.botId);
      return result;
    }
  } catch { /* malformed response */ }
  return result.ok ? { ok: false, status: 502 } : result;
}

export async function refreshSession(previous = currentSession()) {
  if (!previous || previous.expiresAt <= Date.now()) return { ok: false, status: 401 } as const;
  const existing = refreshing.get(previous.botId);
  if (existing) return existing;
  const task = request<Pick<ZoneSession, "accessToken" | "expiresAt">>(
    previous.zoneEndpoint + "/v1/session/refresh",
    { method: "POST", headers: { Authorization: "Bearer " + previous.accessToken }, signal: AbortSignal.timeout(8000) },
  ).then((result): Result<ZoneSession> => {
    if (!result.ok) return result;
    if (accounts().find((entry) => entry.botId === previous.botId) !== previous) return { ok: false, status: 401 };
    const next = { ...previous, accessToken: result.data.accessToken, expiresAt: result.data.expiresAt };
    if (!validSession(next)) return { ok: false, status: 502 };
    saveSession(next);
    return { ok: true, data: next };
  }).finally(() => { refreshing.delete(previous.botId); });
  refreshing.set(previous.botId, task);
  return task;
}

export async function freshSession(botId: string): Promise<Result<ZoneSession>> {
  const previous = currentSession();
  if (!previous || previous.botId !== botId) return { ok: false, status: 0 };
  if (previous.expiresAt <= Date.now()) return { ok: false, status: 401 };
  const refreshed = previous.expiresAt - Date.now() < 5 * 60_000 ? await refreshSession(previous) : null;
  const grant = refreshed?.ok ? refreshed.data : previous;
  if (currentSession() !== grant) return { ok: false, status: 0 };
  if (refreshed && !refreshed.ok && refreshed.status === 401) return refreshed;
  if (grant.expiresAt <= Date.now()) return { ok: false, status: 401 };
  return { ok: true, data: grant };
}

export async function zoneRead<T>(view: "files" | "database", path: string | null, query: string, signal: AbortSignal) {
  const active = currentSession();
  if (!active) return { ok: false, status: 401 } as const;
  const session = await freshSession(active.botId);
  if (!session.ok) return session;
  const grant = session.data;
  if (signal.aborted) return { ok: false, status: 0 } as const;
  const suffix = path === null ? "" : "/" + path.split("/").map(encodeURIComponent).join("/");
  const response = await request<T>(`${grant.zoneEndpoint}/v1/${view}/${grant.botId}${suffix}${query}`, {
    signal, headers: { Authorization: "Bearer " + grant.accessToken },
  });
  if (signal.aborted || currentSession()?.botId !== grant.botId) return { ok: false, status: 0 } as const;
  return response;
}

export async function saveSnapshotFile(botId: string, path: string, expected: string, text: string) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  const suffix = path.split("/").map(encodeURIComponent).join("/");
  return request<{ ok: true }>(`${active.zoneEndpoint}/v1/files/${active.botId}/${suffix}`, {
    method: "PUT",
    headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify({ expected, text }),
  });
}

export async function saveDatabaseCell(botId: string, change: {
  table: string; column: string; key: string; expected: string | null; value: string | null;
}) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return request<{ ok: true }>(`${active.zoneEndpoint}/v1/database/${botId}`, {
    method: "PUT", signal: AbortSignal.timeout(8000),
    headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify(change),
  });
}

export async function fileAction(botId: string, action: { action: string; path: string; destination?: string; data?: string }) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return request<{ ok: true }>(`${active.zoneEndpoint}/v1/files/${botId}`, {
    method: "POST", headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify(action),
  });
}

export async function previewRouter(botId: string, blocked_paths: string[]) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return request<{ blockedMatchers: string[]; applied: false }>(`${active.zoneEndpoint}/v1/router/${botId}/preview`, {
    method: "POST", headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify({ blocked_paths }),
  });
}

export type PhpVersions = { current: string; installed: { version: string; fullVersion: string }[] };
export async function phpVersions(botId: string, version?: string) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return request<PhpVersions>(`${active.zoneEndpoint}/v1/php/${botId}`, {
    method: version === undefined ? "GET" : "PUT",
    headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
    ...(version === undefined ? {} : { body: JSON.stringify({ version }) }),
  });
}

export async function setBotLifecycle(botId: string, action: "start" | "stop") {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return request<{ botId: string; state: string; draining: boolean; publicRoute: string }>(
    `${active.zoneEndpoint}/v1/php/${botId}/lifecycle`, {
      method: "PUT", headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
      body: JSON.stringify({ action }), signal: AbortSignal.timeout(210000),
    });
}

export async function setBotScheduler(botId: string, enabled: boolean) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return request<{ botId: string; enabled: boolean; pendingDrain: boolean; applied: boolean; phpVersion?: string }>(
    `${active.zoneEndpoint}/v1/php/${botId}/scheduler`, {
      method: "PUT", headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }), signal: AbortSignal.timeout(45000),
    });
}

export async function queryDatabase(botId: string, sql: string, confirmWrite = false) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return request<{ columns: string[]; rows: (string | null)[][]; truncated: boolean; readOnly: boolean; affectedRows?: number }>(
    `${active.zoneEndpoint}/v1/database/${botId}/query`, {
      method: "POST", headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
      body: JSON.stringify({ sql, confirm_write: confirmWrite }),
    });
}

export async function downloadFile(botId: string, path: string) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  const suffix = path.split("/").map(encodeURIComponent).join("/");
  try {
    const response = await fetch(`${active.zoneEndpoint}/v1/download/${botId}/${suffix}`, {
      headers: { Authorization: "Bearer " + active.accessToken }, credentials: "omit", cache: "no-store", redirect: "error",
    });
    if (!response.ok) return { ok: false, status: response.status } as const;
    return { ok: true, data: await response.blob() } as const;
  } catch { return { ok: false, status: 0 } as const; }
}

export async function downloadTable(botId: string, table: string) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  try {
    const url = `${active.zoneEndpoint}/v1/database/${botId}/export?${new URLSearchParams({ table })}`;
    const response = await fetch(url, { headers: { Authorization: "Bearer " + active.accessToken }, credentials: "omit", cache: "no-store", redirect: "error" });
    if (!response.ok) return { ok: false, status: response.status } as const;
    return { ok: true, data: await response.blob() } as const;
  } catch { return { ok: false, status: 0 } as const; }
}

export async function importTable(botId: string, table: string, sql: string, apply: boolean) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return request<{ table: string; rows: number; applied: boolean; schemaVerified?: boolean; existingKeyConflicts?: number | null }>(`${active.zoneEndpoint}/v1/database/${botId}/table-import`, {
    method: "POST", headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify({ table, sql, apply }), signal: AbortSignal.timeout(35000),
  });
}

export async function changeDatabaseRow(botId: string, change: {
  action: "insert" | "delete"; table: string; values: Record<string, string | null>;
}) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return request<{ ok: true }>(`${active.zoneEndpoint}/v1/database/${botId}/rows`, {
    method: "POST", headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify(change),
  });
}

export async function deleteDatabaseRows(botId: string, table: string, rows: Record<string, string | null>[]) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return request<{ ok: true; deleted: number }>(`${active.zoneEndpoint}/v1/database/${botId}/rows/batch-delete`, {
    method: "POST", headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify({ table, rows }), signal: AbortSignal.timeout(15000),
  });
}
