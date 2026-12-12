import { useAccessEpoch } from "./browser-epoch.js";
import { exchangeAtZone } from "./browser-exchange.js";
import { relocate, type RelocationEnv } from "./browser-relocate.js";

type Env = RelocationEnv;

const origin = "https://t4panel.mehrnet.com";
const headers = {
  "Access-Control-Allow-Origin": origin,
  "Access-Control-Allow-Headers": "Authorization",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
  "Cache-Control": "no-store",
};

const hex = (bytes: ArrayBuffer) => Array.from(new Uint8Array(bytes),
  (byte) => byte.toString(16).padStart(2, "0")).join("");

const error = (status: number, code: string) => Response.json({ error: code }, { status, headers });

async function exchange(env: Env, botId: string, zoneId: string, username?: string, epoch?: number) {
  const data = await exchangeAtZone(env, botId, zoneId, epoch);
  if (!data) return error(503, "zone_unavailable");
  return Response.json({ botId, zoneId, ...data, ...(username ? { username } : {}) }, { headers });
}

export default {
  async fetch(request: Request, env: Env) {
    const path = new URL(request.url).pathname;
    if (!["/v1/bot-session", "/v1/session/relocate"].includes(path)) return error(404, "not_found");
    if (request.headers.get("origin") !== origin) return error(403, "origin_denied");
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers });
    if (request.method !== "POST") return error(405, "method_not_allowed");
    if (path === "/v1/session/relocate") {
      const token = request.headers.get("authorization")?.match(/^Bearer (\S{1,256})$/)?.[1];
      if (!token) return error(401, "invalid_session");
      try {
        const result = await relocate(env, token);
        return "data" in result ? Response.json(result.data, { headers }) : error(result.status, result.error);
      } catch (cause) {
        console.warn("Zone relocation failed", cause instanceof Error ? cause.name : "unknown");
        return error(503, "session_unavailable");
      }
    }
    const basic = request.headers.get("authorization")?.match(/^Basic ([A-Za-z0-9+/]{88,116}={0,2})$/i)?.[1];
    if (!basic || basic.length % 4 !== 0) return error(401, "invalid_credentials");
    let decoded: string;
    try { decoded = atob(basic); } catch { return error(401, "invalid_credentials"); }
    const [, botId, password] = decoded.match(/^([1-9][0-9]{0,19}):([a-f0-9]{64})$/) ?? [];
    if (!botId || !password) return error(401, "invalid_credentials");
    try {
      const useEpoch = useAccessEpoch(env.ENFORCE_ACCESS_EPOCH, env.ACCESS_EPOCH_BOTS, botId);
      const digest = hex(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(password)));
      const account = await env.ACCESS.prepare(
        useEpoch ? `SELECT p.zone, p.username, p.status AS placement_status, o.epoch, o.phase AS ownership_phase, o.owner_zone FROM bot_credentials c
          LEFT JOIN bot_placements p ON c.bot=p.bot LEFT JOIN runtime_ownership_candidate o ON o.bot=c.bot
          WHERE c.bot=? AND c.digest=?`
          : "SELECT p.zone, p.username FROM bot_credentials c LEFT JOIN bot_placements p ON c.bot = p.bot WHERE c.bot = ? AND c.digest = ?",
      ).bind(botId, digest).first<{ zone: string | null; username?: string | null; epoch?: number;
        ownership_phase?: string | null; owner_zone?: string | null; placement_status?: string | null }>();
      if (!account) return error(401, "invalid_credentials");
      if (useEpoch && (!Number.isSafeInteger(account.epoch) || (account.epoch ?? 0) < 1
          || account.ownership_phase !== "active" || !account.zone || account.owner_zone !== account.zone
          || !["live", "running"].includes(account.placement_status ?? ""))) {
        return error(503, "zone_unavailable");
      }
      const username = account.username && /^[A-Za-z0-9_]{5,32}$/.test(account.username) ? account.username : undefined;
      return account.zone ? await exchange(env, botId, account.zone, username, useEpoch ? account.epoch : undefined)
        : error(503, "zone_unavailable");
    } catch (cause) {
      console.warn("Zone session request failed", cause instanceof Error ? cause.name : "unknown");
      return error(503, "session_unavailable");
    }
  },
};
