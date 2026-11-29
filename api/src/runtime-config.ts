import { readFile } from "node:fs/promises";
import { isAbsolute, join, resolve } from "node:path";
import { readActivation } from "./activate-release.js";
import { releaseManifest } from "./release-manifest.js";

interface CronJob {
  id: string;
  entrypoint: string;
  socket: string;
  everySeconds: number;
}

export async function runtimeConfig(options: {
  output: string; repositories: string; bot: string; deploymentId: string;
  webEntrypoint: string; jobs: readonly CronJob[];
}, selected?: { active: string; previous: string | null }) {
  const { output, repositories, bot, deploymentId, webEntrypoint, jobs } = options;
  if (!/^[1-9][0-9]{0,19}$/.test(bot)) throw new Error("Invalid bot ID");
  const tenant = resolve(output, bot);
  const selection = selected ?? await readActivation(join(tenant, "activation.json"));
  if (!selection) throw new Error("No active revision");
  const manifest = releaseManifest(repositories, bot, selection.active);
  const release = join(tenant, "releases", selection.active);
  if (await readFile(join(release, "manifest.json"), "utf8") !== JSON.stringify(manifest) + "\n") {
    throw new Error("Selected release manifest mismatch");
  }
  const source = join(release, "source");
  const runtime = join(tenant, "runtime");
  const paths = new Set(manifest.files.map(({ path }) => path));
  const filename = (entrypoint: string) => {
    if (!entrypoint.endsWith(".php") || !paths.has(entrypoint)) throw new Error("Entrypoint outside release manifest");
    return join(source, entrypoint);
  };
  const ids = new Set<string>();
  const cron = jobs.map((job) => {
    if (!/^[A-Za-z0-9_-]{1,64}$/.test(job.id) || ids.has(job.id) || !isAbsolute(job.socket) ||
        !Number.isSafeInteger(job.everySeconds) || job.everySeconds < 1) {
      throw new Error("Invalid scheduled job");
    }
    ids.add(job.id);
    return { id: job.id, bot_id: bot, deployment_id: deploymentId, package_key: manifest.packageKey,
      version: manifest.version, release_revision: selection.active, instance_dir: runtime, release_dir: source, socket: job.socket,
      script: job.entrypoint, script_filename: filename(job.entrypoint), script_name: "/" + job.entrypoint,
      every_seconds: job.everySeconds, timeout_seconds: 10 };
  });
  return { revision: selection.active, previous: selection.previous, runtime,
    web: { SCRIPT_FILENAME: filename(webEntrypoint) }, jobs: cron };
}
