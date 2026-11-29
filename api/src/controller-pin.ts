import { execFile } from "node:child_process";
import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { promisify } from "node:util";
import { pilotBotIds } from "./pilot-bots.js";
import type { zoneRuntimeOwner } from "./zone-runtime-owner.js";

type ApplyPin = NonNullable<Parameters<typeof zoneRuntimeOwner>[1]["applyPinnedSource"]>;
const exec = promisify(execFile);

export function controllerPin(binary: string, stateDir = "/var/lib/botsaz-zone", native?: { endpoint: string; revisions: readonly string[] }): ApplyPin {
  return async (scope, source, revision) => {
    const { bot, deployment, tenant } = scope;
    if (!pilotBotIds.has(bot) || !deployment ||
        !/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(revision) ||
        source !== join(tenant, "releases", revision, "source")) {
      throw new Error("Invalid controller pin scope");
    }
    const state = JSON.parse(await readFile(join(stateDir, "deployments", bot + ".json"), "utf8"));
    if (state.bot_id !== bot || state.deployment_id !== deployment ||
        (state.pinned_source !== undefined && typeof state.pinned_source !== "string")) {
      throw new Error("Deployment identity or pin changed");
    }
    if (native && (!native.revisions.includes(revision) ||
        !native.revisions.some((commit) => state.pinned_source === join(tenant, "releases", commit, "source")))) {
      throw new Error("Native switch is outside the expected revision pair");
    }
    // The controller repeats the comparison under its lock.
    await exec(binary, ["pin-source", "--state-dir", stateDir, "--bot", bot,
      "--deployment", deployment, "--expected=" + (state.pinned_source ?? ""), "--source=" + source,
      ...(native ? ["--endpoint-url", native.endpoint] : [])],
    { timeout: 90_000, maxBuffer: 65_536 });
  };
}
