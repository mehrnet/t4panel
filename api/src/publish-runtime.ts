import { assertRuntimeRecovered } from "./runtime-switch.js";
import { mkdir, rename, rm, rmdir, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { runtimeConfig } from "./runtime-config.js";

type Projection = Parameters<typeof runtimeConfig>[0];

export async function publishRuntime(
  options: Projection & { expectedRevision: string },
  validate: (staged: string) => Promise<void>,
) {
  if (!/^[1-9][0-9]{0,19}$/.test(options.bot)) throw new Error("Invalid bot ID");
  const tenant = resolve(options.output, options.bot);
  // Coordinate with the activation writer so publication cannot lag a concurrent selection.
  const lock = join(tenant, ".activation-lock");
  await mkdir(lock, { mode: 0o700 });
  const staged = join(lock, "runtime.json");
  try {
    await assertRuntimeRecovered(tenant);
    await writeFile(staged, await prepareRuntime(options), { mode: 0o600, flag: "wx" });
    await validate(staged);
    const published = join(tenant, "runtime.json");
    await rename(staged, published);
    return published;
  } finally {
    await rm(staged, { force: true });
    await rmdir(lock);
  }
}

export async function prepareRuntime(
  options: Projection & { expectedRevision: string }, selected?: Parameters<typeof runtimeConfig>[1],
) {
  const configuration = await runtimeConfig(options, selected);
  if (configuration.revision !== options.expectedRevision) throw new Error("Active revision changed");
  const scheduler = resolve(options.output, options.bot, "scheduler");
  const state_dir = join(scheduler, "state");
  const log_dir = join(scheduler, "logs");
  await mkdir(state_dir, { recursive: true, mode: 0o700 });
  await mkdir(log_dir, { recursive: true, mode: 0o700 });
  return JSON.stringify({ ...configuration, state_dir, log_dir }) + "\n";
}
