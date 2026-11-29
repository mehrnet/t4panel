import { mkdir, open, readFile, rename, rm, rmdir } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { overlayZoneScheduler } from "./zone-scheduler-overlay.js";
import { pilotBotIds } from "./pilot-bots.js";

type Scope = Parameters<typeof overlayZoneScheduler>[1];

export async function reconcileZoneScheduler(options: {
  generated: string; published: string; runtime: string | null; scope: Scope;
}) {
  const generated = resolve(options.generated);
  const published = resolve(options.published);
  if (generated === published || (options.runtime !== null && resolve(options.runtime) === published) ||
      !pilotBotIds.has(options.scope.bot)) {
    throw new Error("Invalid scheduler reconciliation scope");
  }

  const lock = published + ".reconcile-lock";
  await mkdir(lock, { mode: 0o700 });
  const staged = join(lock, "scheduler.json");
  try {
    const base = await readFile(generated, "utf8");
    const legacy = JSON.parse(base);
    if (!Array.isArray(legacy?.jobs) || legacy.jobs.some((job: unknown) => !validJob(job))) {
      throw new Error("Invalid generated scheduler document");
    }
    const document = options.runtime === null ? base : JSON.stringify(overlayZoneScheduler(
      legacy, options.scope, JSON.parse(await readFile(options.runtime, "utf8")),
    )) + "\n";
    const file = await open(staged, "wx", 0o640);
    try {
      await file.writeFile(document);
      await file.sync();
    } finally {
      await file.close();
    }
    await rename(staged, published);
    const directory = await open(dirname(published), "r");
    try {
      await directory.sync();
    } finally {
      await directory.close();
    }
  } finally {
    await rm(staged, { force: true });
    await rmdir(lock);
  }
}

function validJob(job: unknown) {
  if (!job || typeof job !== "object") return false;
  const row = job as Record<string, unknown>;
  return ["id", "bot_id", "deployment_id", "script", "socket", "script_filename", "release_dir"]
    .every((key) => typeof row[key] === "string");
}
