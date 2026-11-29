import { execFileSync } from "node:child_process";
import { lstat } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { pilotBotIds } from "./pilot-bots.js";

interface BotWorkers {
  bot: string;
  web: string;
  cron: string;
}

export async function checkNativeWorkerLayout(root: string, profiles: readonly BotWorkers[]) {
  if (root === "/" || resolve(root) !== root || !Array.isArray(profiles) || profiles.length === 0) {
    throw new Error("Invalid worker layout");
  }
  await checkManagedAncestors(root);
  const bots = new Set<string>();
  const uids = new Set<number>();
  const gids = new Set<number>();

  for (const profile of profiles) {
    if (!profile || !pilotBotIds.has(profile.bot) || bots.has(profile.bot)) {
      throw new Error("Invalid or repeated pilot bot");
    }
    bots.add(profile.bot);
    const runtime = join(root, profile.bot, "runtime");
    await checkManagedAncestors(runtime);
    for (const role of ["web", "cron"] as const) {
      const account = profile[role];
      const { uid, gid } = workerIdentity(account);
      if (uids.has(uid) || gids.has(gid)) throw new Error("Worker identity is reused");
      uids.add(uid);
      gids.add(gid);
      const path = join(runtime, role);
      const directory = await lstat(path);
      if (!directory.isDirectory() || directory.uid !== uid || directory.gid !== gid ||
          (directory.mode & 0o7777) !== 0o700) {
        throw new Error("Worker directory must be private and owned by its worker");
      }
      execFileSync("/usr/bin/setpriv", [
        "--reuid=" + uid, "--regid=" + gid, "--clear-groups", "/usr/bin/test", "-x", path,
      ], { timeout: 3000 });
    }
  }
}

async function checkManagedAncestors(path: string) {
  for (let current = path; ; current = dirname(current)) {
    const directory = await lstat(current);
    if (!directory.isDirectory() || directory.uid !== 0 || (directory.mode & 0o022) !== 0) {
      throw new Error("Worker path has an unmanaged directory");
    }
    if (current === "/") return;
  }
}

function workerIdentity(account: string) {
  if (typeof account !== "string" || !/^[a-z_][a-z0-9_-]{0,31}$/.test(account)) {
    throw new Error("Invalid worker account");
  }
  const id = (flag: string) => execFileSync("/usr/bin/id", [flag, "--", account], {
    encoding: "utf8", timeout: 3000, maxBuffer: 4096,
  }).trim();
  const uid = Number(id("-u"));
  const gid = Number(id("-g"));
  if (![uid, gid].every((value) => Number.isInteger(value) && value >= 1000 && value < 65534) ||
      id("-G") !== String(gid) || id("-gn") !== account) {
    throw new Error("Worker needs a dedicated unprivileged UID and GID without supplementary groups");
  }
  return { uid, gid };
}
