import { execFileSync } from "node:child_process";
import { mkdir, mkdtemp, rename, rm } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { validSourcePath } from "./file-path.js";
import { publishFiles, type Deployment, type ReviewedFile } from "./publish-files.js";

interface Baseline {
  package_key: string;
  version: string;
  files: ReviewedFile[];
  deleted: string[];
}

export async function importBaseline(
  root: string, stateRoot: string, bot: string, deployment: Deployment & Pick<Baseline, "package_key" | "version">,
  review: Pick<Baseline, "files" | "deleted">,
) {
  const { package_key, version } = deployment;
  if (![package_key, version].every((value) => /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(value)) ||
      resolve(deployment.release_dir) !== resolve(stateRoot, "releases", package_key, version, "current")) {
    throw new Error("Invalid release provenance");
  }
  const files = new Set(review.files.map(({ path }) => path));
  if (review.deleted.length > 100 || new Set(review.deleted).size !== review.deleted.length ||
      review.deleted.some((path) => !validSourcePath(path) || files.has(path))) {
    throw new Error("Invalid reviewed deletions");
  }
  const stage = await mkdtemp(join(root, ".baseline-"));
  try {
    await publishFiles(stage, stateRoot, bot, deployment, review.files);
    const work = join(stage, "repo");
    await mkdir(work, { mode: 0o700 });
    for (const { path, origin } of review.files) {
      const target = join(work, path);
      await mkdir(dirname(target), { recursive: true });
      await rename(join(stage, bot, origin, path), target);
    }
    const revision = commitBaseline(work, { package_key, version, ...review });
    await rename(work, join(root, bot));
    return revision;
  } finally {
    await rm(stage, { recursive: true, force: true });
  }
}

function commitBaseline(work: string, baseline: Baseline) {
  const git = (args: string[], input?: string) => execFileSync("git", args, {
    cwd: work, input, encoding: "utf8", timeout: 10_000,
    env: { PATH: process.env.PATH, GIT_CONFIG_NOSYSTEM: "1", GIT_CONFIG_GLOBAL: "/dev/null" },
  }).trim();
  git(["init", "--quiet", "--template=", "--initial-branch=baseline"]);
  for (const { path } of baseline.files) git(["add", "--force", "--", path]);
  git(["-c", "user.name=t4panel", "-c", "user.email=t4panel@localhost",
    "commit", "--quiet", "--allow-empty", "--no-gpg-sign", "-F", "-"],
  "Import reviewed Botsaz baseline\n\n" + JSON.stringify(baseline));
  const revision = git(["rev-parse", "HEAD"]);
  git(["update-ref", "refs/t4panel/baseline", revision]);
  return revision;
}
