import { join, resolve } from "node:path";
import { validSourcePath } from "./file-path.js";
import { pilotBotIds } from "./pilot-bots.js";
import type { runtimeConfig } from "./runtime-config.js";

interface ZoneJob {
  id: string;
  bot_id: string;
  deployment_id: string;
  script: string;
  socket: string;
  script_filename: string;
  release_dir: string;
  release_revision?: string;
}

type Runtime = Awaited<ReturnType<typeof runtimeConfig>>;

export function overlayZoneScheduler<T extends { jobs: readonly ZoneJob[] }>(
  legacy: T, scope: { bot: string; deployment: string; tenant: string }, runtime: Runtime,
) {
  const { bot, deployment, tenant } = scope;
  if (!pilotBotIds.has(bot) || !deployment || resolve(tenant) !== tenant ||
      !/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(runtime.revision) ||
      runtime.runtime !== join(tenant, "runtime")) throw new Error("Invalid scheduler overlay scope");

  const source = join(tenant, "releases", runtime.revision, "source");
  const selected = new Map(runtime.jobs.map((job) => [job.id, job]));
  const scoped = legacy.jobs.filter((job) => job.bot_id === bot && job.deployment_id === deployment);
  if (selected.size !== runtime.jobs.length || scoped.length !== selected.size) {
    throw new Error("Scheduler job inventory differs");
  }
  const jobs = legacy.jobs.map((original) => {
    if (original.bot_id !== bot || original.deployment_id !== deployment) return original;
    const replacement = selected.get(original.id);
    if (!replacement || replacement.bot_id !== bot || replacement.deployment_id !== deployment ||
        replacement.release_revision !== runtime.revision || replacement.release_dir !== source ||
        replacement.instance_dir !== runtime.runtime || !validSourcePath(original.script) ||
        !original.script.endsWith(".php") || replacement.script !== original.script ||
        replacement.script_filename !== join(source, original.script) || replacement.socket !== original.socket) {
      throw new Error("Invalid scheduler job overlay");
    }
    selected.delete(original.id);
    return { ...original, release_dir: source, script_filename: replacement.script_filename,
      release_revision: runtime.revision };
  });
  if (selected.size !== 0) throw new Error("Unmatched scheduler overlay");
  return { ...legacy, jobs };
}
