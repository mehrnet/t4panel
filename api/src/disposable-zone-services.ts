import { execFile } from "node:child_process";
import { mkdtemp, readFile, rename, rm, writeFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { promisify } from "node:util";
import type { zoneRuntimeOwner } from "./zone-runtime-owner.js";

type Services = Parameters<typeof zoneRuntimeOwner>[1];
const exec = promisify(execFile);

export function disposableZoneServices(options: {
  prefix: string; generatedNginx: string; generatedScheduler: string;
  installedNginx: string; installedScheduler: string;
  applyPinnedSource?: Services["applyPinnedSource"];
  verifyWeb: (revision: string) => Promise<void>;
  verifyScheduler: (revision: string, since: number) => Promise<void>;
}): Services {
  const prefix = resolve(options.prefix);
  const paths = [options.generatedNginx, options.generatedScheduler,
    options.installedNginx, options.installedScheduler];
  if (prefix === "/" || new Set(paths).size !== paths.length ||
      paths.some((path) => resolve(path) !== path || !path.startsWith(prefix + "/"))) {
    throw new Error("Expected distinct disposable configuration paths beneath prefix");
  }

  const nginx = (path: string, ...args: string[]) =>
    exec("nginx", ["-p", prefix + "/", "-c", path, ...args], { timeout: 5000 });

  return {
    applyPinnedSource: options.applyPinnedSource,
    async generated() {
      const [nginx, scheduler] = await Promise.all([
        readFile(options.generatedNginx, "utf8"), readFile(options.generatedScheduler, "utf8"),
      ]);
      return { nginx, scheduler: JSON.parse(scheduler) };
    },
    async validateNginx(config) {
      await stage(options.installedNginx, config, async (file) => { await nginx(file, "-t"); });
    },
    async applyNginx(config, revision) {
      await stage(options.installedNginx, config, async (file) => {
        await nginx(file, "-t");
        await rename(file, options.installedNginx);
      });
      await nginx(options.installedNginx, "-s", "reload");
      await options.verifyWeb(revision);
    },
    async applyScheduler(config, revision) {
      await stage(options.installedScheduler, JSON.stringify(config) + "\n", async (file) => {
        await rename(file, options.installedScheduler);
      });
      // Keep the scheduler running so it retains its own state and observes the replacement.
      await options.verifyScheduler(revision, Date.now());
    },
  };
}

async function stage(path: string, data: string, use: (file: string) => Promise<void>) {
  const directory = await mkdtemp(join(dirname(path), ".t4panel-zone-"));
  try {
    const file = join(directory, "candidate");
    await writeFile(file, data, { flag: "wx", mode: 0o640 });
    await use(file);
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
}
