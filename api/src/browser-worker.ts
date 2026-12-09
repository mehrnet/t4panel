interface Env {
  ACCESS: {
    prepare(sql: string): {
      bind(...params: string[]): { first<T>(): Promise<T | null> };
    };
  };
  ZONE_ROUTES?: string;
  EXTRA_ZONE_ROUTES?: string;
  ENFORCE_ACCESS_EPOCH?: string;
}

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
  const zones = JSON.parse(env.ZONE_ROUTES ?? "{}") as Record<string, { endpoint: string; key: string }>;
  const extra = Object.hasOwn(zones, zoneId) ? {} : JSON.parse(env.EXTRA_ZONE_ROUTES ?? "{}") as typeof zones;
  const route = Object.hasOwn(zones, zoneId) ? zones[zoneId] : Object.hasOwn(extra, zoneId) ? extra[zoneId] : undefined;
  if (!route || !/^[0-9a-f]{64}$/.test(route.key)) return error(503, "zone_unavailable");
  const url = new URL(route.endpoint);
  if (url.protocol !== "https:" || url.username || url.password || url.pathname !== "/" || url.search || url.hash) {
    return error(503, "zone_unavailable");
  }
  const now = Math.floor(Date.now() / 1000);
  const claims = epoch === undefined ? `exchange:${botId}:${zoneId}:${now + 30}:${now + 8 * 3600}`
    : `exchange2:${botId}:${zoneId}:${epoch}:${now + 30}:${now + 8 * 3600}`;
  const key = Uint8Array.from(route.key.match(/../g) ?? [], (byte) => parseInt(byte, 16));
  const hmac = await crypto.subtle.importKey("raw", key, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const signature = hex(await crypto.subtle.sign("HMAC", hmac, new TextEncoder().encode(claims)));
  const data = await exchangeRequest(url, claims + "." + signature);
  if (!data || typeof data.accessToken !== "string" || data.accessToken.length === 0 || data.accessToken.length > 256
      || typeof data.expiresAt !== "number" || !Number.isSafeInteger(data.expiresAt)
      || data.expiresAt <= Date.now() || data.expiresAt > (Math.floor(Date.now() / 1000) + 3600) * 1000) {
    return error(503, "zone_unavailable");
  }
  return Response.json({ botId, zoneId, zoneEndpoint: url.origin,
    accessToken: data.accessToken, expiresAt: data.expiresAt, ...(username ? { username } : {}) }, { headers });
}

async function exchangeRequest(url: URL, token: string) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 5000);
  try {
    const response = await fetch(new URL("/v1/session/refresh", url), {
      method: "POST", headers: { Authorization: "Bearer " + token },
      redirect: "manual", signal: controller.signal,
    });
    if (!response.ok || !response.body) return null;
    const reader = response.body.getReader();
    const chunks: Uint8Array[] = [];
    let size = 0;
    try {
      while (true) {
        const chunk = await reader.read();
        if (chunk.done) break;
        size += chunk.value.length;
        if (size > 4096) { controller.abort(); return null; }
        chunks.push(chunk.value);
      }
    } finally { reader.releaseLock(); }
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.length; }
    const result: unknown = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
    return result && typeof result === "object" ? result as { accessToken?: unknown; expiresAt?: unknown } : null;
  } finally {
    clearTimeout(timer);
  }
}

export default {
  async fetch(request: Request, env: Env) {
    if (new URL(request.url).pathname !== "/v1/bot-session") return error(404, "not_found");
    if (request.headers.get("origin") !== origin) return error(403, "origin_denied");
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers });
    if (request.method !== "POST") return error(405, "method_not_allowed");
    const basic = request.headers.get("authorization")?.match(/^Basic ([A-Za-z0-9+/]{88,116}={0,2})$/i)?.[1];
    if (!basic || basic.length % 4 !== 0) return error(401, "invalid_credentials");
    let decoded: string;
    try { decoded = atob(basic); } catch { return error(401, "invalid_credentials"); }
    const [, botId, password] = decoded.match(/^([1-9][0-9]{0,19}):([a-f0-9]{64})$/) ?? [];
    if (!botId || !password) return error(401, "invalid_credentials");
    try {
      if (env.ENFORCE_ACCESS_EPOCH !== undefined && !["0", "1"].includes(env.ENFORCE_ACCESS_EPOCH)) {
        return error(503, "session_unavailable");
      }
      const useEpoch = env.ENFORCE_ACCESS_EPOCH === "1";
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
