import type { PlacementInventory } from "./owner-access.js";

export function placementInventory(endpoint: URL, token: string, fetcher = fetch): PlacementInventory {
  if (endpoint.protocol !== "https:" || endpoint.username || endpoint.password || !token) {
    throw new Error("inventory requires HTTPS and scoped credentials");
  }
  const base = new URL(endpoint.href);
  return {
    async lookup(botId) {
      const url = new URL(base);
      url.searchParams.set("botId", botId);
      const response = await fetcher(url, {
        headers: { Authorization: "Bearer " + token },
        redirect: "error",
        signal: AbortSignal.timeout(2000),
      });
      if (!response.ok) return null;
      const row: unknown = await response.json();
      if (!row || typeof row !== "object" || !("botId" in row) || row.botId !== botId ||
          !("zoneId" in row) || typeof row.zoneId !== "string" ||
          !/^[a-z0-9][a-z0-9-]{0,62}$/.test(row.zoneId) ||
          !("confirmedAt" in row) || typeof row.confirmedAt !== "number") return null;
      return { zoneId: row.zoneId, confirmedAt: row.confirmedAt };
    },
  };
}
