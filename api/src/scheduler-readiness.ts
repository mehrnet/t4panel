import { constants } from "node:fs";
import { open, readFile } from "node:fs/promises";
import { join } from "node:path";
import { setTimeout } from "node:timers/promises";

interface Job {
  id: string;
  bot_id: string;
  deployment_id: string;
  release_revision: string;
}

const maxTail = 1024 * 1024;

async function events(path: string) {
  const file = await open(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK)
    .catch((error: NodeJS.ErrnoException) => {
      if (error.code === "ENOENT") return null;
      throw error;
    });
  if (!file) return [];
  try {
    const stat = await file.stat();
    if (!stat.isFile()) throw new Error("Invalid scheduler log");
    const buffer = Buffer.alloc(Math.min(stat.size, maxTail));
    const { bytesRead } = await file.read(buffer, 0, buffer.length, stat.size - buffer.length);
    const lines = buffer.subarray(0, bytesRead).toString().split("\n");
    return lines.slice(stat.size > maxTail ? 1 : 0, -1).flatMap((line) => {
      try {
        const event = JSON.parse(line);
        return event && typeof event === "object" ? [event] : [];
      } catch {
        return [];
      }
    });
  } finally { await file.close(); }
}

export function schedulerReadiness(options: {
  logRoot: string; botId: string; jobId: string; timeoutMs?: number;
}) {
  const { logRoot, botId, jobId, timeoutMs = 15_000 } = options;
  if (!/^[1-9][0-9]{0,19}$/.test(botId) || !/^[A-Za-z0-9_-]{1,64}$/.test(jobId) ||
      !Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 120_000) {
    throw new Error("Invalid scheduler readiness settings");
  }
  return async (path: string, revision: string, since: number) => {
    const document = JSON.parse(await readFile(path, "utf8")) as { revision: string; jobs: Job[] };
    const job = document.jobs.find((entry) => entry.id === jobId && entry.bot_id === botId);
    if (!job || !job.deployment_id || job.release_revision !== revision || document.revision !== revision ||
        !/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(revision) || !Number.isFinite(since)) {
      throw new Error("Readiness job is outside the selected revision");
    }
    const deadline = performance.now() + timeoutMs;
    do {
      const now = Date.now();
      const days = new Set([since, now].map((time) => new Date(time).toISOString().slice(0, 10)));
      for (const day of days) {
        const log = await events(join(logRoot, botId, "runs-" + day + ".jsonl"));
        if (log.some((event) => event.bot_id === botId && event.job_id === jobId &&
            event.deployment_id === job.deployment_id && event.release_revision === revision &&
            event.ok === true && event.timeout === false && typeof event.run_id === "string" &&
            event.run_id.length > 0 && Date.parse(event.started_at) > since &&
            Date.parse(event.finished_at) >= Date.parse(event.started_at) &&
            Date.parse(event.finished_at) <= Date.now())) return;
      }
      const remaining = deadline - performance.now();
      if (remaining > 0) await setTimeout(Math.min(100, remaining));
    } while (performance.now() < deadline);
    throw new Error("No fresh successful scheduler run for selected revision");
  };
}
