/** Bounded, authenticated browser-session exchanges with configured zones. */
export interface ZoneRoutes { ZONE_ROUTES?: string; EXTRA_ZONE_ROUTES?: string }
export type ZoneRoute = { url: URL; key: Uint8Array<ArrayBuffer> };

export function zoneRoute(env: ZoneRoutes, zoneId: string): ZoneRoute | null {
  if (!/^[a-z0-9][a-z0-9-]{0,62}$/.test(zoneId)) return null;
  const zones = JSON.parse(env.ZONE_ROUTES ?? "{}") as Record<string, { endpoint: string; key: string }>;
  const extra = Object.hasOwn(zones, zoneId) ? {} : JSON.parse(env.EXTRA_ZONE_ROUTES ?? "{}") as typeof zones;
  const route = Object.hasOwn(zones, zoneId) ? zones[zoneId] : Object.hasOwn(extra, zoneId) ? extra[zoneId] : undefined;
  if (!route || typeof route.key !== "string" || !/^[0-9a-f]{64}$/.test(route.key)
      || typeof route.endpoint !== "string") return null;
  const url = new URL(route.endpoint);
  if (url.protocol !== "https:" || url.username || url.password || url.pathname !== "/" || url.search || url.hash) return null;
  return { url, key: Uint8Array.from(route.key.match(/../g) ?? [], (byte) => parseInt(byte, 16)) };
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
    const reader = response.body.getReader(), chunks: Uint8Array[] = [];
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
  } finally { clearTimeout(timer); }
}

export async function exchangeAtZone(env: ZoneRoutes, botId: string, zoneId: string, epoch?: number,
  deadline?: number, relocate = false) {
  const route = zoneRoute(env, zoneId);
  if (!route) return null;
  const now = Math.floor(Date.now() / 1000), limit = deadline ?? now + 8 * 3600;
  if (!Number.isSafeInteger(limit) || limit <= now || limit > now + 8 * 3600 || (relocate && epoch === undefined)) return null;
  const expires = Math.min(now + 30, limit);
  const claims = epoch === undefined ? `exchange:${botId}:${zoneId}:${expires}:${limit}`
    : `${relocate ? "relocate2" : "exchange2"}:${botId}:${zoneId}:${epoch}:${expires}:${limit}`;
  const hmac = await crypto.subtle.importKey("raw", route.key, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const bytes = await crypto.subtle.sign("HMAC", hmac, new TextEncoder().encode(claims));
  const signature = Array.from(new Uint8Array(bytes), (byte) => byte.toString(16).padStart(2, "0")).join("");
  const data = await exchangeRequest(route.url, claims + "." + signature);
  if (!data || typeof data.accessToken !== "string" || data.accessToken.length === 0 || data.accessToken.length > 256
      || typeof data.expiresAt !== "number" || !Number.isSafeInteger(data.expiresAt)
      || data.expiresAt <= Date.now() || data.expiresAt > Math.min((Math.floor(Date.now() / 1000) + 3600) * 1000, limit * 1000)) return null;
  return { zoneEndpoint: route.url.origin, accessToken: data.accessToken, expiresAt: data.expiresAt };
}
