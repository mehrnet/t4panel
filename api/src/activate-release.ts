import { assertRuntimeRecovered } from "./runtime-switch.js";
import { execFileSync } from "node:child_process";
import { mkdir, readFile, rename, rm, rmdir, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { reviewedBytes } from "./publish-files.js";
import { releaseManifest } from "./release-manifest.js";

interface Activation {
  active: string;
  previous: string | null;
}

export async function activateRelease(options: {
  output: string; repositories: string; bot: string; revision: string;
  expectedActive: string | null; entrypoints: readonly string[];
}) {
  const { output, repositories, bot, revision, expectedActive, entrypoints } = options;
  const manifest = releaseManifest(repositories, bot, revision);
  const tenant = join(output, bot);
  const release = join(tenant, "releases", revision);
  const lock = join(tenant, ".activation-lock");
  await mkdir(lock, { mode: 0o700 });
  try {
    await assertRuntimeRecovered(tenant);
    const state = join(tenant, "activation.json");
    const previous = await readActivation(state);
    if ((previous?.active ?? null) !== expectedActive) throw new Error("Active revision changed");
    if (await readFile(join(release, "manifest.json"), "utf8") !== JSON.stringify(manifest) + "\n") {
      throw new Error("Staged manifest does not match pinned revision");
    }
    await validateSource(release, manifest, entrypoints);
    if (previous?.active === revision) return previous;
    const next = { active: revision, previous: previous?.active ?? null };
    const pending = join(lock, "activation.json");
    await writeFile(pending, JSON.stringify(next) + "\n", { mode: 0o600, flag: "wx" });
    await rename(pending, state);
    return next;
  } finally {
    await rm(join(lock, "activation.json"), { force: true });
    await rmdir(lock);
  }
}

export async function readActivation(path: string): Promise<Activation | null> {
  try {
    const record = JSON.parse(await readFile(path, "utf8")) as Activation;
    const revision = /^(?:[a-f0-9]{40}|[a-f0-9]{64})$/;
    if (!revision.test(record.active) || (record.previous !== null && !revision.test(record.previous))) {
      throw new Error("Invalid activation record");
    }
    return record;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return null;
    throw error;
  }
}

export async function validateSource(
  release: string, manifest: ReturnType<typeof releaseManifest>, entrypoints: readonly string[],
) {
  const paths = new Set(manifest.files.map(({ path }) => path));
  if (!entrypoints.length || entrypoints.some((path) => !path.endsWith(".php") || !paths.has(path))) {
    throw new Error("Required PHP entrypoint missing");
  }
  for (const file of manifest.files) {
    const bytes = await reviewedBytes(join(release, "source", file.path), file.sha256);
    if (file.path.endsWith(".php")) {
      try {
        execFileSync("php", ["-n", "-l"], { input: bytes, timeout: 5000, stdio: ["pipe", "ignore", "ignore"] });
      } catch {
        throw new Error("PHP lint failed for " + file.path);
      }
    }
  }
}
