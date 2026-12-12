import type { Result, ZoneSession } from "./api";
import { request } from "./http";

export type SessionContext = {
  apiOrigin: string;
  current: () => ZoneSession | null;
  find: (botId: string) => ZoneSession | undefined;
  save: (session: ZoneSession) => void;
  valid: (session: ZoneSession | null) => session is ZoneSession;
};
const refreshing = new WeakMap<ZoneSession, Promise<Result<ZoneSession>>>();
const relocating = new WeakMap<ZoneSession, Promise<Result<ZoneSession>>>();
const successors = new WeakMap<ZoneSession, ZoneSession>();

export function sessionFollows(previous: ZoneSession, current: ZoneSession | null): current is ZoneSession {
  for (let item: ZoneSession | undefined = previous, count = 0; item && count < 128; count++) {
    if (item === current) return true;
    item = successors.get(item);
  }
  return false;
}

function deadline(previous: ZoneSession): number | null {
  const match = /^zone2:([1-9][0-9]{0,19}):([a-z0-9][a-z0-9-]{0,62}):[1-9][0-9]{0,15}:[1-9][0-9]{0,15}:([1-9][0-9]{0,15})\.[0-9a-f]{64}$/.exec(previous.accessToken);
  if (!match || match[1] !== previous.botId || match[2] !== previous.zoneId) return null;
  const value = Number(match[3]);
  return Number.isSafeInteger(value) ? value : null;
}

function acceptMove(context: SessionContext, previous: ZoneSession, value: ZoneSession, limit: number): boolean {
  try {
    return context.valid(value) && value.botId === previous.botId && value.zoneId !== previous.zoneId
      && /^[a-z0-9][a-z0-9-]{0,62}$/.test(value.zoneId) && value.accessToken.length > 0
      && value.accessToken.length <= 256 && Number.isSafeInteger(value.expiresAt)
      && deadline(value) === limit && value.expiresAt > Date.now()
      && value.expiresAt <= Math.min(Date.now() + 3600000, limit * 1000);
  } catch { return false; }
}

export function relocateSession(context: SessionContext, previous: ZoneSession): Promise<Result<ZoneSession>> {
  const limit = deadline(previous);
  if (limit === null || previous.expiresAt <= Date.now()) return Promise.resolve({ ok: false, status: 404 });
  if (context.find(previous.botId) !== previous) return Promise.resolve({ ok: false, status: 0 });
  const existing = relocating.get(previous);
  if (existing) return existing;
  const task = request<ZoneSession>(context.apiOrigin + "/v1/session/relocate", {
    method: "POST", headers: { Authorization: "Bearer " + previous.accessToken }, signal: AbortSignal.timeout(8000),
  }).then((result): Result<ZoneSession> => {
    if (!result.ok) return result;
    if (context.find(previous.botId) !== previous) return { ok: false, status: 0 };
    if (!acceptMove(context, previous, result.data, limit)) return { ok: false, status: 502 };
    context.save(result.data);
    successors.set(previous, result.data);
    return result;
  }).finally(() => { relocating.delete(previous); });
  relocating.set(previous, task);
  return task;
}

export function refreshSession(context: SessionContext, previous: ZoneSession | null): Promise<Result<ZoneSession>> {
  if (!previous || previous.expiresAt <= Date.now()) return Promise.resolve({ ok: false, status: 401 });
  if (context.find(previous.botId) !== previous) return Promise.resolve({ ok: false, status: 0 });
  const existing = refreshing.get(previous);
  if (existing) return existing;
  const task = (async (): Promise<Result<ZoneSession>> => {
    const result = await request<Pick<ZoneSession, "accessToken" | "expiresAt">>(previous.zoneEndpoint + "/v1/session/refresh", {
      method: "POST", headers: { Authorization: "Bearer " + previous.accessToken }, signal: AbortSignal.timeout(8000),
    });
    if (!result.ok && (result.status === 401 || result.status === 0)) {
      const moved = await relocateSession(context, previous);
      if (moved.ok) return moved;
      if (moved.status === 503) return { ok: false, status: 503, error: "session_relocation_pending" };
      if (result.status === 401 && moved.status !== 401 && moved.status !== 404) return moved;
    }
    if (!result.ok) return result;
    if (context.find(previous.botId) !== previous) return { ok: false, status: 401 };
    if (!result.data || typeof result.data.accessToken !== "string" || typeof result.data.expiresAt !== "number") {
      return { ok: false, status: 502 };
    }
    const next = { ...previous, accessToken: result.data.accessToken, expiresAt: result.data.expiresAt };
    if (!context.valid(next)) return { ok: false, status: 502 };
    context.save(next);
    successors.set(previous, next);
    return { ok: true, data: next };
  })().finally(() => { refreshing.delete(previous); });
  refreshing.set(previous, task);
  return task;
}

export async function freshSession(context: SessionContext, botId: string): Promise<Result<ZoneSession>> {
  const previous = context.current();
  if (!previous || previous.botId !== botId) return { ok: false, status: 0 };
  if (previous.expiresAt <= Date.now()) return { ok: false, status: 401 };
  const refreshed = previous.expiresAt - Date.now() < 5 * 60_000 ? await refreshSession(context, previous) : null;
  const grant = refreshed?.ok ? refreshed.data : previous;
  if (context.current() !== grant) return { ok: false, status: 0 };
  if (refreshed && !refreshed.ok && (refreshed.status === 401 || refreshed.error === "session_relocation_pending")) return refreshed;
  if (grant.expiresAt <= Date.now()) return { ok: false, status: 401 };
  return { ok: true, data: grant };
}

async function retryOnSuccessor<T>(context: SessionContext, previous: ZoneSession, next: ZoneSession,
  old: URL, init: RequestInit, result: Result<T>, send: (url: string, init: RequestInit) => Promise<Result<T>>): Promise<Result<T>> {
  const moved = next.zoneId !== previous.zoneId || next.zoneEndpoint !== previous.zoneEndpoint;
  if ((init.method ?? "GET").toUpperCase() !== "GET") {
    if (result.ok) return result;
    return moved && result.status === 401 ? { ok: false, status: 409, error: "session_moved_retry" }
      : { ok: false, status: 0, error: "outcome_unknown_after_move" };
  }
  if (result.ok && !moved) return result;
  const target = new URL(next.zoneEndpoint);
  target.pathname = old.pathname; target.search = old.search;
  const headers = new Headers(init.headers);
  headers.set("Authorization", "Bearer " + next.accessToken);
  const retried = await send(target.href, { ...init, headers });
  return init.signal?.aborted || context.current() !== next ? { ok: false, status: 0 } : retried;
}

async function withRelocation<T>(context: SessionContext, previous: ZoneSession, url: string,
  init: RequestInit, send: (url: string, init: RequestInit) => Promise<Result<T>>): Promise<Result<T>> {
  const result = await send(url, init);
  if (init.signal?.aborted) return { ok: false, status: 0 };
  const active = context.current();
  if (!sessionFollows(previous, active)) return { ok: false, status: 0 };
  if (active === previous && (result.ok || (result.status !== 401 && result.status !== 0))) return result;
  if (active !== previous && !result.ok && result.status !== 401 && result.status !== 0) return result;
  const headers = new Headers(init.headers);
  let old: URL;
  try { old = new URL(url); } catch { return result; }
  if (headers.get("Authorization") !== "Bearer " + previous.accessToken || old.origin !== previous.zoneEndpoint) return result;
  if (active !== previous) return retryOnSuccessor(context, previous, active, old, init, result, send);
  if (result.ok) return result;
  if (context.find(previous.botId) !== previous) return { ok: false, status: 0 };
  const moved = await relocateSession(context, previous);
  if (init.signal?.aborted || (moved.ok ? context.current() !== moved.data : context.current() !== previous)) {
    return { ok: false, status: 0 };
  }
  if (!moved.ok) {
    if (moved.status === 503 && result.status === 401) return { ok: false, status: 503, error: "session_relocation_pending" };
    if (result.status === 401 && moved.status !== 401 && moved.status !== 404) return moved;
    return result;
  }
  return retryOnSuccessor(context, previous, moved.data, old, init, result, send);
}

export function zoneRequest<T>(context: SessionContext, previous: ZoneSession, url: string,
  init: RequestInit = {}): Promise<Result<T>> {
  return withRelocation(context, previous, url, init, (target, options) => request<T>(target, options));
}

export function zoneDownload(context: SessionContext, previous: ZoneSession, url: string): Promise<Result<Blob>> {
  const init = { headers: { Authorization: "Bearer " + previous.accessToken } };
  return withRelocation(context, previous, url, init, async (target, options) => {
    try {
      const response = await fetch(target, { credentials: "omit", cache: "no-store", redirect: "error", ...options });
      return response.ok ? { ok: true, data: await response.blob() } : { ok: false, status: response.status };
    } catch { return { ok: false, status: 0 }; }
  });
}

export function zoneParsed<T>(context: SessionContext, previous: ZoneSession, url: string,
  signal: AbortSignal, parse: (response: Response) => Promise<T | undefined>): Promise<Result<T>> {
  const init = { headers: { Authorization: "Bearer " + previous.accessToken }, signal };
  return withRelocation(context, previous, url, init, async (target, options) => {
    try {
      const response = await fetch(target, { credentials: "omit", cache: "no-store", redirect: "error", ...options });
      if (!response.ok) {
        if (response.body) void response.body.cancel().catch(() => undefined);
        return { ok: false, status: response.status };
      }
      const value = await parse(response);
      return value === undefined ? { ok: false, status: 502 } : { ok: true, data: value };
    } catch { return { ok: false, status: 0 }; }
  });
}
