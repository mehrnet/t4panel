import { validSourcePath } from "./file-path.js";
import { createHmac } from "node:crypto";

export type ReadView = "files" | "database";

export function signReadGrant(botId: string, zoneId: string, view: ReadView, key: string, now = Date.now()) {
  if (!/^[1-9][0-9]{0,19}$/.test(botId) || !/^[a-z0-9][a-z0-9-]{0,62}$/.test(zoneId)
      || !/^[0-9a-f]{64}$/.test(key)) throw new Error("Invalid agent grant configuration");
  const claims = ["v1", botId, zoneId, view, Math.floor(now / 1000) + 30].join(":");
  return claims + "." + createHmac("sha256", Buffer.from(key, "hex")).update(claims).digest("hex");
}

function agentRequester(raw: string, fetcher = fetch) {
  const entries: Record<string, { endpoint: string; key: string }> = JSON.parse(raw);
  return async (botId: string, zoneId: string, view: ReadView, path: string, query = "", requestId?: string) => {
    const target = Object.hasOwn(entries, zoneId) ? entries[zoneId] : undefined;
    if (!target) return null;
    const url = new URL(target.endpoint);
    if (url.protocol !== "https:" || url.username || url.password) return null;
    url.pathname = path;
    url.search = query;
    url.hash = "";
    const grant = signReadGrant(botId, zoneId, view, target.key);
    return fetcher(url, {
      headers: { Authorization: "Bearer " + grant, ...(requestId ? { "X-Request-ID": requestId } : {}) },
      redirect: "error",
      signal: AbortSignal.timeout(2000),
    });
  };
}

export function agentAccess(raw: string, fetcher = fetch) {
  const request = agentRequester(raw, fetcher);
  return async (bot: string, zone: string, view: ReadView, requestId?: string) =>
    (await request(bot, zone, view, `/v1/read-access/${bot}/${view}`, "", requestId))?.status === 204;
}

export function agentFiles(raw: string, fetcher = fetch) {
  const request = agentRequester(raw, fetcher);
  return async (bot: string, zone: string, path: string | null, requestId?: string) => {
    if (path !== null && !validSourcePath(path)) return new Response(null, { status: 404 });
    const suffix = path === null ? "" : "/" + path.split("/").map(encodeURIComponent).join("/");
    return request(bot, zone, "files", `/v1/files/${bot}${suffix}`, "", requestId);
  };
}

export function agentDatabase(raw: string, fetcher = fetch) {
  const request = agentRequester(raw, fetcher);
  return async (bot: string, zone: string, params: URLSearchParams, requestId?: string) => {
    const query = new URLSearchParams();
    for (const [key, value] of params) {
      if (key === "botId") continue;
      if (query.has(key) || !validDatabaseParam(key, value)) return new Response(null, { status: 400 });
      query.set(key, value);
    }
    return request(bot, zone, "database", `/v1/database/${bot}`, query.toString(), requestId);
  };
}

function validDatabaseParam(key: string, value: string) {
  if (key === "table") return /^[A-Za-z0-9_]{1,64}$/.test(value);
  if (!/^[0-9]{1,5}$/.test(value)) return false;
  const number = Number(value);
  if (key === "limit") return number >= 1 && number <= 25;
  return key === "offset" && number <= 10_000;
}
