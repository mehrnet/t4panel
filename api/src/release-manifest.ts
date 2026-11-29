import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { join } from "node:path";
import { validSourcePath } from "./file-path.js";
import type { ReviewedFile } from "./publish-files.js";

const objectId = /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/;

export function releaseManifest(root: string, bot: string, revision: string) {
  if (!/^[1-9][0-9]{0,19}$/.test(bot) || !objectId.test(revision)) {
    throw new Error("Invalid bot or revision");
  }
  const git = (...args: string[]) => execFileSync("git", ["--git-dir", join(root, bot, ".git"), ...args], {
    env: { PATH: process.env.PATH, GIT_CONFIG_NOSYSTEM: "1", GIT_CONFIG_GLOBAL: "/dev/null", GIT_NO_REPLACE_OBJECTS: "1" },
    timeout: 10_000, maxBuffer: 2_000_000, stdio: ["ignore", "pipe", "pipe"],
  });
  const baseline = git("rev-parse", "--verify", "refs/t4panel/baseline^{commit}").toString().trim();
  if (git("cat-file", "-t", revision).toString().trim() !== "commit") throw new Error("Expected a commit");
  git("merge-base", "--is-ancestor", baseline, revision);
  if (revision !== baseline) {
    const reachable = git("rev-parse", "--verify", "refs/t4panel/draft^{commit}").toString().trim();
    git("merge-base", "--is-ancestor", revision, reachable);
  }
  const provenance = JSON.parse(git("show", "-s", "--format=%b", baseline).toString()) as {
    package_key: string; version: string; files: ReviewedFile[]; deleted: string[];
  };
  const shared = new Map(provenance.files.filter((file) => file.origin === "shared")
    .map((file) => [file.path, file.sha256]));
  const entries = git("ls-tree", "-rz", revision).toString().split("\0").slice(0, -1);
  if (entries.length > 100) throw new Error("Release exceeds file limit");
  const files = entries.map((entry) => releaseFile(entry, shared, git));
  const paths = new Set(files.map((file) => file.path));
  const deleted = [...new Set([...provenance.deleted, ...provenance.files.map((file) => file.path)])]
    .filter((path) => !paths.has(path)).sort();
  return { botId: bot, revision, baseline, packageKey: provenance.package_key,
    version: provenance.version, files, deleted };
}

function releaseFile(entry: string, shared: Map<string, string>, git: (...args: string[]) => Buffer) {
  const match = /^100644 blob ([0-9a-f]+)\t(.+)$/s.exec(entry);
  if (!match?.[1] || !match[2] || !validSourcePath(match[2])) throw new Error("Invalid release entry");
  const [, blob, path] = match;
  const size = Number(git("cat-file", "-s", blob).toString().trim());
  if (!Number.isSafeInteger(size) || size < 0 || size > 65536) throw new Error("Invalid release file size");
  const bytes = git("cat-file", "blob", blob);
  new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  const sha256 = createHash("sha256").update(bytes).digest("hex");
  return { path, sha256, size, origin: shared.get(path) === sha256 ? "shared" : "private" };
}
