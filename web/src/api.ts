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
import { freshSession as fresh, refreshSession as refresh, zoneRequest as zone, zoneDownload, zoneParsed, type SessionContext } from "./session-transport";
export { sessionFollows } from "./session-transport";

const storageKey = "t4panel.zone-sessions";
declare const __T4PANEL_API_ORIGIN__: string;
const apiOrigin = typeof __T4PANEL_API_ORIGIN__ === "string" ? __T4PANEL_API_ORIGIN__ : "https://t4panel-api.mehrnet.com";
const [accounts, setAccounts] = createSignal<ZoneSession[]>([]);
const [activeBot, setActiveBot] = createSignal<string>();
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

const sessionContext: SessionContext = { apiOrigin, current: currentSession,
  find: (botId) => accounts().find((entry) => entry.botId === botId), save: saveSession, valid: validSession };

export async function signIn(username: string, password: string): Promise<Result<ZoneSession>> {
  const result = await request<ZoneSession>(apiOrigin + "/v1/bot-session", {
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

export const refreshSession = (previous = currentSession()) => refresh(sessionContext, previous);
export const freshSession = (botId: string) => fresh(sessionContext, botId);
export const zoneRequest = <T>(session: ZoneSession, url: string, init?: RequestInit) => zone<T>(sessionContext, session, url, init);
export const zoneReport = <T>(session: ZoneSession, url: string, signal: AbortSignal,
  parse: (response: Response) => Promise<T | undefined>) => zoneParsed(sessionContext, session, url, signal, parse);

export async function zoneRead<T>(view: "files" | "database", path: string | null, query: string, signal: AbortSignal) {
  const active = currentSession();
  if (!active) return { ok: false, status: 401 } as const;
  const session = await freshSession(active.botId);
  if (!session.ok) return session;
  const grant = session.data;
  if (signal.aborted) return { ok: false, status: 0 } as const;
  const suffix = path === null ? "" : "/" + path.split("/").map(encodeURIComponent).join("/");
  const response = await zoneRequest<T>(grant, `${grant.zoneEndpoint}/v1/${view}/${grant.botId}${suffix}${query}`, {
    signal, headers: { Authorization: "Bearer " + grant.accessToken },
  });
  if (signal.aborted || currentSession()?.botId !== grant.botId) return { ok: false, status: 0 } as const;
  return response;
}

export async function saveSnapshotFile(botId: string, path: string, expected: string, text: string) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  const suffix = path.split("/").map(encodeURIComponent).join("/");
  return zoneRequest<{ ok: true }>(active, `${active.zoneEndpoint}/v1/files/${active.botId}/${suffix}`, {
    method: "PUT",
    headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify({ expected, text }),
  });
}

export async function saveDatabaseCell(botId: string, change: {
  table: string; column: string; key: string; expected: string | null; value: string | null;
}) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return zoneRequest<{ ok: true }>(active, `${active.zoneEndpoint}/v1/database/${botId}`, {
    method: "PUT", signal: AbortSignal.timeout(8000),
    headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify(change),
  });
}

export async function fileAction(botId: string, action: { action: string; path: string; destination?: string; data?: string }) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return zoneRequest<{ ok: true }>(active, `${active.zoneEndpoint}/v1/files/${botId}`, {
    method: "POST", headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify(action),
  });
}

export async function previewRouter(botId: string, blocked_paths: string[]) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return zoneRequest<{ blockedMatchers: string[]; applied: false }>(active, `${active.zoneEndpoint}/v1/router/${botId}/preview`, {
    method: "POST", headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify({ blocked_paths }),
  });
}

export type PhpVersions = { current: string; installed: { version: string; fullVersion: string }[] };
export async function phpVersions(botId: string, version?: string) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return zoneRequest<PhpVersions>(active, `${active.zoneEndpoint}/v1/php/${botId}`, {
    method: version === undefined ? "GET" : "PUT",
    headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
    ...(version === undefined ? {} : { body: JSON.stringify({ version }) }),
  });
}

export async function setBotLifecycle(botId: string, action: "start" | "stop") {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return zoneRequest<{ botId: string; state: string; draining: boolean; publicRoute: string }>(active,
    `${active.zoneEndpoint}/v1/php/${botId}/lifecycle`, {
      method: "PUT", headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
      body: JSON.stringify({ action }), signal: AbortSignal.timeout(210000),
    });
}

export async function queryDatabase(botId: string, sql: string, confirmWrite = false) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return zoneRequest<{ columns: string[]; rows: (string | null)[][]; truncated: boolean; readOnly: boolean; affectedRows?: number }>(active,
    `${active.zoneEndpoint}/v1/database/${botId}/query`, {
      method: "POST", headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
      body: JSON.stringify({ sql, confirm_write: confirmWrite }), signal: AbortSignal.timeout(15000),
    });
}

export async function downloadFile(botId: string, path: string) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  const suffix = path.split("/").map(encodeURIComponent).join("/");
  return zoneDownload(sessionContext, active, `${active.zoneEndpoint}/v1/download/${botId}/${suffix}`);
}

export async function downloadTable(botId: string, table: string) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  const url = `${active.zoneEndpoint}/v1/database/${botId}/export?${new URLSearchParams({ table })}`;
  return zoneDownload(sessionContext, active, url);
}

export async function importTable(botId: string, table: string, sql: string, apply: boolean) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return zoneRequest<{ table: string; rows: number; applied: boolean; schemaVerified?: boolean; existingKeyConflicts?: number | null }>(active, `${active.zoneEndpoint}/v1/database/${botId}/table-import`, {
    method: "POST", headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify({ table, sql, apply }), signal: AbortSignal.timeout(35000),
  });
}

export async function changeDatabaseRow(botId: string, change: {
  action: "insert" | "delete"; table: string; values: Record<string, string | null>;
}) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return zoneRequest<{ ok: true }>(active, `${active.zoneEndpoint}/v1/database/${botId}/rows`, {
    method: "POST", headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify(change), signal: AbortSignal.timeout(15000),
  });
}

export async function deleteDatabaseRows(botId: string, table: string, rows: Record<string, string | null>[]) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return zoneRequest<{ ok: true; deleted: number }>(active, `${active.zoneEndpoint}/v1/database/${botId}/rows/batch-delete`, {
    method: "POST", headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify({ table, rows }), signal: AbortSignal.timeout(15000),
  });
}
