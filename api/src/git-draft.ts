import { execFileSync, spawnSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { validSourcePath } from "./file-path.js";

const baseline = "refs/t4panel/baseline";
const draft = "refs/t4panel/draft";

type Edit =
  | { kind: "create" | "edit"; path: string; text: string }
  | { kind: "rename"; path: string; to: string }
  | { kind: "delete"; path: string }
  | { kind: "discard" };

export class DraftConflict extends Error {}

export function gitDraft(root: string, bot: string) {
  if (!/^[1-9][0-9]{0,19}$/.test(bot)) throw new Error("Invalid bot ID");
  const repo = join(root, bot, ".git");
  const env = { PATH: process.env.PATH, GIT_CONFIG_NOSYSTEM: "1", GIT_CONFIG_GLOBAL: "/dev/null",
    GIT_AUTHOR_NAME: "t4panel", GIT_AUTHOR_EMAIL: "t4panel@localhost",
    GIT_COMMITTER_NAME: "t4panel", GIT_COMMITTER_EMAIL: "t4panel@localhost" };
  const options = { env, encoding: "utf8" as const, timeout: 10_000, maxBuffer: 2_000_000 };
  const git = (args: string[], input?: string, index?: string) => execFileSync(
    "git", ["--git-dir", repo, ...args], { ...options, input, env: { ...env, GIT_INDEX_FILE: index } },
  );
  const base = git(["rev-parse", "--verify", baseline + "^{commit}"]).trim();
  const current = () => {
    const lookup = spawnSync("git", ["--git-dir", repo, "show-ref", "--exists", draft], options);
    if (lookup.status === 2) return { revision: base, previous: "0".repeat(base.length) };
    if (lookup.status !== 0) throw new Error("Draft reference unavailable");
    const revision = git(["rev-parse", "--verify", draft + "^{commit}"]).trim();
    return { revision, previous: revision };
  };
  return {
    revision: () => current().revision,
    diff: (revision = current().revision) => git(["diff", "--no-ext-diff", "--no-textconv", base, revision, "--"]),
    read(path: string) {
      if (!validSourcePath(path)) throw new Error("Invalid source path");
      const revision = current().revision;
      return { revision, text: git(["cat-file", "blob", revision + ":" + path]) };
    },
    apply(expected: string, edit: Edit, actor: string) {
      if (!/^[A-Za-z0-9_-]{1,128}$/.test(actor)) throw new Error("Invalid draft actor");
      const { revision, previous } = current();
      if (expected !== revision) throw new DraftConflict("Draft revision changed");
      const next = edit.kind === "discard" && revision === base
        ? base : draftCommit(git, revision, base, edit, actor);
      const result = spawnSync("git", ["--git-dir", repo, "update-ref", draft, next, previous], options);
      if (result.status !== 0) {
        if (current().revision !== expected) throw new DraftConflict("Draft revision changed");
        throw new Error("Draft update failed");
      }
      return next;
    },
  };
}

type Git = (args: string[], input?: string, index?: string) => string;

function draftCommit(git: Git, revision: string, base: string, edit: Edit, actor: string) {
  const directory = mkdtempSync(join(tmpdir(), "t4panel-draft-"));
  try {
    const index = join(directory, "index");
    git(["read-tree", edit.kind === "discard" ? base : revision], undefined, index);
    if (edit.kind !== "discard") editIndex(git, index, edit);
    const tree = git(["write-tree"], undefined, index).trim();
    return git(["commit-tree", tree, "-p", revision, "-F", "-"],
      `Draft ${edit.kind}\n\nActor: ${actor}\n`).trim();
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
}

function editIndex(git: Git, index: string, edit: Exclude<Edit, { kind: "discard" }>) {
  const run = (args: string[], input?: string) => git(args, input, index).trim();
  if (!validSourcePath(edit.path)) throw new Error("Invalid source path");
  const entry = (path: string) => run(["--literal-pathspecs", "ls-files", "--stage", "--", path]);
  const old = entry(edit.path);
  if ((edit.kind === "create") === !!old) throw new Error("Draft path precondition failed");
  if (edit.kind === "rename") {
    if (!validSourcePath(edit.to) || entry(edit.to)) throw new Error("Invalid rename destination");
    const blob = /^100644 ([a-f0-9]+) 0\t/.exec(old)?.[1];
    if (!blob) throw new Error("Expected a regular source file");
    run(["update-index", "--force-remove", "--", edit.path]);
    run(["update-index", "--add", "--cacheinfo", "100644", blob, edit.to]);
  } else if (edit.kind === "delete") {
    run(["update-index", "--force-remove", "--", edit.path]);
  } else {
    if (Buffer.byteLength(edit.text) > 65536) throw new Error("Draft file exceeds preview limit");
    const blob = run(["hash-object", "-w", "--stdin"], edit.text);
    run(["update-index", "--add", "--cacheinfo", "100644", blob, edit.path]);
  }
}
