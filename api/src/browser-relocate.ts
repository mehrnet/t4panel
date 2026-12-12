/** Optional continuity for an epoch-bound session after one verified zone move. */
import { useAccessEpoch } from "./browser-epoch.js";
import { exchangeAtZone, zoneRoute, type ZoneRoutes } from "./browser-exchange.js";

interface Database {
  prepare(sql: string): { bind(...params: string[]): { first<T>(): Promise<T | null> } };
}
export interface RelocationEnv extends ZoneRoutes {
  ACCESS: Database;
  ENFORCE_ACCESS_EPOCH?: string;
  ACCESS_EPOCH_BOTS?: string;
  ENABLE_SESSION_RELOCATION?: string;
}
type Claims = { bot: string; source: string; epoch: number; expiry: number; deadline: number;
  signed: string; signature: Uint8Array<ArrayBuffer> };
type Ownership = { zone: string | null; status: string | null; username: string | null; owner_zone: string | null;
  epoch: number | null; phase: string | null; target_zone: string | null; operation_id: string | null;
  last_source_zone: string | null; last_operation_id: string | null };
type Outcome = { status: number; error: string } | { status: 200; data: Record<string, unknown> };

function parseToken(token: string, now: number): Claims | null {
  if (token.length > 256) return null;
  const match = /^(zone2:([1-9][0-9]{0,19}):([a-z0-9][a-z0-9-]{0,62}):([1-9][0-9]{0,15}):([1-9][0-9]{0,15}):([1-9][0-9]{0,15}))\.([0-9a-f]{64})$/.exec(token);
  if (!match) return null;
  const [, signed, bot, source, rawEpoch, rawExpiry, rawDeadline, hex] = match;
  if (!signed || !bot || !source || !rawEpoch || !rawExpiry || !rawDeadline || !hex) return null;
  const epoch = Number(rawEpoch), expiry = Number(rawExpiry), deadline = Number(rawDeadline);
  if (![epoch, expiry, deadline].every(Number.isSafeInteger) || epoch > Number.MAX_SAFE_INTEGER - 2
      || expiry <= now || expiry > now + 3600 || deadline < expiry || deadline > now + 8 * 3600
      || deadline < 8 * 3600) return null;
  return { signed, bot, source, epoch, expiry, deadline,
    signature: Uint8Array.from(hex.match(/../g) ?? [], (byte) => parseInt(byte, 16)) };
}

async function authenticate(env: RelocationEnv, claims: Claims): Promise<boolean> {
  const source = zoneRoute(env, claims.source);
  if (!source) return false;
  const key = await crypto.subtle.importKey("raw", source.key, { name: "HMAC", hash: "SHA-256" }, false, ["verify"]);
  return crypto.subtle.verify("HMAC", key, claims.signature, new TextEncoder().encode(claims.signed));
}

async function ownership(db: Database, bot: string): Promise<Ownership | null> {
  return db.prepare(`SELECT p.zone,p.status,p.username,o.owner_zone,o.epoch,o.phase,o.target_zone,
    o.operation_id,o.last_source_zone,o.last_operation_id FROM bot_placements p
    JOIN runtime_ownership_candidate o ON o.bot=p.bot WHERE p.bot=?`).bind(bot).first<Ownership>();
}

function eligible(row: Ownership | null, claims: Claims): row is Ownership & { zone: string; epoch: number } {
  return !!row && typeof row.zone === "string" && row.zone !== claims.source && row.owner_zone === row.zone
    && ["live", "running"].includes(row.status ?? "") && row.phase === "active"
    && row.target_zone === null && row.operation_id === null && row.last_source_zone === claims.source
    && typeof row.last_operation_id === "string" && /^[0-9a-f]{32}$/.test(row.last_operation_id)
    && Number.isSafeInteger(row.epoch) && row.epoch === claims.epoch + 2;
}

export async function relocate(env: RelocationEnv, token: string): Promise<Outcome> {
  if (env.ENABLE_SESSION_RELOCATION !== "1") return { status: 404, error: "not_found" };
  const claims = parseToken(token, Math.floor(Date.now() / 1000));
  if (!claims || !await authenticate(env, claims)) return { status: 401, error: "invalid_session" };
  if (!useAccessEpoch(env.ENFORCE_ACCESS_EPOCH, env.ACCESS_EPOCH_BOTS, claims.bot)) {
    return { status: 503, error: "session_unavailable" };
  }
  const row = await ownership(env.ACCESS, claims.bot);
  if (!eligible(row, claims)) return { status: 503, error: "session_unavailable" };
  if (claims.expiry <= Math.floor(Date.now() / 1000)) return { status: 401, error: "invalid_session" };
  const result = await exchangeAtZone(env, claims.bot, row.zone, row.epoch, claims.deadline, true);
  if (!result) return { status: 503, error: "session_unavailable" };
  const latest = await ownership(env.ACCESS, claims.bot);
  if (!eligible(latest, claims) || latest.zone !== row.zone || latest.epoch !== row.epoch
      || latest.last_operation_id !== row.last_operation_id) return { status: 503, error: "session_unavailable" };
  if (claims.expiry <= Math.floor(Date.now() / 1000)) return { status: 401, error: "invalid_session" };
  const username = latest.username && /^[A-Za-z0-9_]{5,32}$/.test(latest.username) ? latest.username : undefined;
  return { status: 200, data: { botId: claims.bot, zoneId: row.zone, ...result, ...(username ? { username } : {}) } };
}
