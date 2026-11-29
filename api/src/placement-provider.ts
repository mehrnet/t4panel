import { readFile } from "node:fs/promises";
import type { Placement } from "./owner-access.js";
import { bearerMatches } from "./owner-http.js";

export function snapshotPlacement(path: string) {
  return async (botId: string): Promise<Placement | null> => {
    const rows: unknown = JSON.parse(await readFile(path, "utf8"));
    if (!Array.isArray(rows)) return null;
    const matches = rows.filter((row) => row && typeof row === "object" && row.botId === botId);
    if (matches.length !== 1) return null;
    const row = matches[0];
    if (typeof row.zoneId !== "string" || !/^[a-z0-9][a-z0-9-]{0,62}$/.test(row.zoneId)
        || !Number.isSafeInteger(row.confirmedAt)) return null;
    return { zoneId: row.zoneId, confirmedAt: row.confirmedAt };
  };
}

export function placementHandler(
  lookup: (botId: string) => Promise<Placement | null>,
  allowed: ReadonlySet<string>,
  token: string,
) {
  const respond = (status: number, body: object) =>
    Response.json(body, { status, headers: { "Cache-Control": "no-store" } });
  return async (request: Request) => {
    if (!bearerMatches(request, token)) return respond(401, { error: "unauthorized" });
    if (request.method !== "GET") return respond(405, { error: "method_not_allowed" });
    const ids = new URL(request.url).searchParams.getAll("botId");
    const [botId] = ids;
    if (ids.length !== 1 || !botId || !allowed.has(botId)) return respond(404, { error: "not_found" });
    const placement = await lookup(botId).catch(() => null);
    if (!placement) return respond(503, { error: "placement_unavailable" });
    const { zoneId, confirmedAt } = placement;
    return respond(200, { botId, zoneId, confirmedAt });
  };
}
