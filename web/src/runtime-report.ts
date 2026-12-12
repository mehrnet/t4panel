import type { Report } from "./runtime-status-view";

const MAX_BYTES = 256 * 1024;
const MAX_SECONDS = 8_640_000_000;
type RecordValue = Record<string, unknown>;

function record(value: unknown): value is RecordValue {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function choice(value: unknown, options: readonly string[]): value is string {
  return typeof value === "string" && options.includes(value);
}

function count(value: unknown): number | undefined {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : undefined;
}

function seconds(value: unknown): number | undefined {
  const parsed = count(value);
  return parsed !== undefined && parsed <= MAX_SECONDS ? parsed : undefined;
}

function schedulerFields(value: RecordValue): Report["scheduler"] {
  const enabled = typeof value.enabled === "boolean" ? value.enabled : null;
  const exitCode = typeof value.exitCode === "number" && Number.isInteger(value.exitCode)
    && value.exitCode >= -2147483648 && value.exitCode <= 2147483647 ? value.exitCode : null;
  return { health: value.health as string, enabled,
    activity: typeof value.activity === "string" && value.activity.length <= 64 ? value.activity : undefined,
    queuedSince: seconds(value.queuedSince), lastStart: seconds(value.lastStart), lastFinish: seconds(value.lastFinish),
    exitCode, attempts: count(value.attempts), succeeded: count(value.succeeded), failed: count(value.failed),
    skippedOrExit75: count(value.skippedOrExit75), overlapSkips: count(value.overlapSkips),
    capacitySkips: count(value.capacitySkips), capacityCoalesced: count(value.capacityCoalesced),
    interrupted: count(value.interrupted) };
}

export function parseRuntimeReport(value: unknown, botId: string): Report | undefined {
  if (!record(value) || (value.botId !== undefined && value.botId !== botId)
      || (value.lifecycle !== undefined && !record(value.lifecycle)) || !record(value.php) || !record(value.webhook)
      || !record(value.scheduler) || !record(value.logs)) return undefined;
  const lifecycle = record(value.lifecycle) ? value.lifecycle : { state: "unknown", canChange: false };
  const { php, webhook, scheduler, logs } = value;
  if (!choice(lifecycle.state, ["unknown", "starting", "running", "stopping", "stopped"])
      || typeof lifecycle.canChange !== "boolean" || !choice(php.health, ["unknown", "reachable"])
      || !choice(webhook.health, ["unknown"]) || !choice(scheduler.health, ["unknown", "active", "error"])
      || !(logs.phpErrorTail === null || (typeof logs.phpErrorTail === "string" && logs.phpErrorTail.length <= 65536))
      || !(logs.cronTail === undefined || logs.cronTail === null
        || (typeof logs.cronTail === "string" && logs.cronTail.length <= 65536))) {
    return undefined;
  }
  const result: Report = { lifecycle: { state: lifecycle.state, canChange: lifecycle.canChange },
    php: { health: php.health }, webhook: { health: webhook.health },
    scheduler: schedulerFields(scheduler), logs: { phpErrorTail: logs.phpErrorTail } };
  if (logs.cronTail !== undefined) result.logs.cronTail = logs.cronTail as string | null;
  if (choice(webhook.urlState, ["matching", "other", "absent"])
      && count(webhook.pendingUpdates) !== undefined && seconds(webhook.observedAt) !== undefined) {
    result.webhook.urlState = webhook.urlState as "matching" | "other" | "absent";
    result.webhook.pendingUpdates = count(webhook.pendingUpdates);
    result.webhook.observedAt = seconds(webhook.observedAt);
  }
  return result;
}

export async function readRuntimeReport(response: Response, botId: string): Promise<Report | undefined> {
  if (!response.ok) {
    if (response.body) void response.body.cancel().catch(() => undefined);
    return undefined;
  }
  if (!response.body) return undefined;
  const declared = response.headers.get("content-length");
  if (declared !== null && (!/^\d+$/.test(declared) || Number(declared) > MAX_BYTES)) {
    void response.body.cancel().catch(() => undefined);
    return undefined;
  }
  const reader = response.body.getReader(), chunks: Uint8Array[] = [];
  let size = 0, complete = false;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) { complete = true; break; }
      size += value.length;
      if (size > MAX_BYTES) return undefined;
      chunks.push(value);
    }
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.length; }
    const value: unknown = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
    return parseRuntimeReport(value, botId);
  } catch { return undefined; }
  finally {
    if (!complete) void reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}
