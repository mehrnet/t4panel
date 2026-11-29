import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdir, mkdtemp, rename, rm, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { reviewedBytes } from "./publish-files.js";
import { releaseManifest } from "./release-manifest.js";

export async function materializeRelease(
  roots: { repositories: string; output: string; shared: string }, bot: string, revision: string,
) {
  const manifest = releaseManifest(roots.repositories, bot, revision);
  const tenant = join(roots.output, bot);
  const releases = join(tenant, "releases");
  const runtime = join(tenant, "runtime");
  await mkdir(releases, { recursive: true, mode: 0o700 });
  const staged = await mkdtemp(join(releases, ".stage-"));
  try {
    for (const file of manifest.files) {
      const bytes = file.origin === "shared"
        ? await reviewedBytes(join(roots.shared, file.sha256), file.sha256)
        : execFileSync("git", ["--git-dir", join(roots.repositories, bot, ".git"),
          "cat-file", "blob", revision + ":" + file.path], {
          env: { PATH: process.env.PATH, GIT_NO_REPLACE_OBJECTS: "1",
            GIT_CONFIG_NOSYSTEM: "1", GIT_CONFIG_GLOBAL: "/dev/null" },
          timeout: 10_000, maxBuffer: 65537,
        });
      if (bytes.length !== file.size || createHash("sha256").update(bytes).digest("hex") !== file.sha256) {
        throw new Error("Release file differs from manifest");
      }
      const destination = join(staged, "source", file.path);
      await mkdir(dirname(destination), { recursive: true, mode: 0o700 });
      await writeFile(destination, bytes, { flag: "wx", mode: 0o400 });
    }
    await mkdir(join(staged, "source"), { recursive: true, mode: 0o700 });
    await writeFile(join(staged, "manifest.json"), JSON.stringify(manifest) + "\n", { mode: 0o400 });
    await mkdir(runtime, { recursive: true, mode: 0o700 });
    const release = join(releases, revision);
    await rename(staged, release);
    return { release, runtime };
  } finally {
    await rm(staged, { recursive: true, force: true });
  }
}
