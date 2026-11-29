import { mkdtemp, rename, rm, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { pilotBotIds } from "./pilot-bots.js";

const query = `
SELECT d.bot_id AS botId, d.zone_id AS zoneId,
       MIN(d.updated_at, z.last_heartbeat_at) AS confirmedAt
FROM deployments d JOIN zones z ON z.id = d.zone_id
WHERE d.creation_type = 'bot' AND d.status IN ('live', 'running')
  AND d.bot_id IN (?, ?)
ORDER BY d.bot_id`;

export async function refreshPlacement(config: {
  account: string; database: string; token: string; output: string; groupReadable?: boolean;
}, fetcher = fetch, now = Date.now) {
  const { account, database, token, output } = config;
  if (!/^[a-f0-9]{32}$/.test(account) || !/^[a-f0-9-]{36}$/.test(database) || !token || !output) {
    throw new Error("Invalid placement refresh configuration");
  }
  const response = await fetcher(
    `https://api.cloudflare.com/client/v4/accounts/${account}/d1/database/${database}/query`,
    {
      method: "POST",
      headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
      body: JSON.stringify({ sql: query, params: [...pilotBotIds] }),
      redirect: "error",
      signal: AbortSignal.timeout(5000),
    },
  );
  if (!response.ok) throw new Error("Placement query failed");
  const body = await response.json();
  if (body?.success !== true || body.result?.length !== 1 ||
      body.result[0]?.success !== true || !Array.isArray(body.result[0].results)) {
    throw new Error("Invalid placement query response");
  }
  const rows = normalizeRows(body.result[0].results, now());
  const temporary = await mkdtemp(join(dirname(output), ".t4panel-placement-"));
  try {
    const staged = join(temporary, "snapshot.json");
    await writeFile(staged, JSON.stringify(rows) + "\n", { mode: config.groupReadable ? 0o640 : 0o600 });
    await rename(staged, output);
  } finally {
    await rm(temporary, { recursive: true, force: true });
  }
  return rows.length;
}

function normalizeRows(rows: unknown[], now: number) {
  const seen = new Set<string>();
  return rows.flatMap((value) => {
    if (!value || typeof value !== "object") throw new Error("Invalid placement row");
    const { botId, zoneId, confirmedAt } = value as Record<string, unknown>;
    if (typeof botId !== "string" || !pilotBotIds.has(botId) || seen.has(botId) ||
        typeof zoneId !== "string" || !/^[a-z0-9][a-z0-9-]{0,62}$/.test(zoneId) ||
        (confirmedAt !== null && (typeof confirmedAt !== "number" || !Number.isSafeInteger(confirmedAt)))) {
      throw new Error("Invalid placement row");
    }
    seen.add(botId);
    if (confirmedAt === null || confirmedAt > now || now - confirmedAt >= 300_000) return [];
    return [{ botId, zoneId, confirmedAt }];
  });
}
