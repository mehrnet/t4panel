import { mkdtemp, open, readFile, rename, rm } from "node:fs/promises";
import { join, resolve } from "node:path";
import { pilotBotIds } from "./pilot-bots.js";

const revisionPattern = /^(?:[a-f0-9]{40}|[a-f0-9]{64})$/;
type Scope = { bot: string; deployment: string; tenant: string };

export function pinnedStateWriter(directory: string, reloadWorkers: () => Promise<void>) {
  return async (scope: Scope, source: string, revision: string) => {
    const { bot, deployment, tenant } = scope;
    if (!pilotBotIds.has(bot) || !deployment || !revisionPattern.test(revision) ||
        resolve(tenant) !== tenant || !tenant.endsWith("/" + bot) ||
        !/^\/[A-Za-z0-9_./-]+$/.test(tenant) ||
        source !== join(tenant, "releases", revision, "source")) {
      throw new Error("Invalid pinned deployment scope");
    }
    const path = join(directory, bot + ".json");
    const state = JSON.parse(await readFile(path, "utf8"));
    if (state.bot_id !== bot || state.deployment_id !== deployment) {
      throw new Error("Deployment identity changed");
    }
    await replace(directory, path, JSON.stringify({ ...state, pinned_source: source }) + "\n");
    await reloadWorkers();
  };
}

async function replace(directory: string, path: string, document: string) {
  const stage = await mkdtemp(join(directory, ".pinned-"));
  try {
    const candidate = join(stage, "state.json");
    const file = await open(candidate, "wx", 0o600);
    try {
      await file.writeFile(document);
      await file.sync();
    } finally {
      await file.close();
    }
    await rename(candidate, path);
    const parent = await open(directory, "r");
    try {
      await parent.sync();
    } finally {
      await parent.close();
    }
  } finally {
    await rm(stage, { recursive: true, force: true });
  }
}
