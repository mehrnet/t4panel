import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { controllerPin } from "./controller-pin.js";
import { schedulerReadiness } from "./scheduler-readiness.js";

export function nativeRuntimeOwner(settings: {
  bot: string; deploymentId: string; tenant: string;
  expectedRevision: string; expectedPublished: string; probeJob: string;
  native: { binary: string; endpoint: string; logRoot: string };
}) {
  const { bot, deploymentId, tenant, expectedRevision, expectedPublished, probeJob, native } = settings;
  const revisions = [expectedPublished, expectedRevision];
  if (revisions.some((revision) => !/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(revision)) ||
      new URL(native.endpoint).protocol !== "https:") throw new Error("Invalid native deployment settings");
  const pin = controllerPin(native.binary, undefined, { endpoint: native.endpoint, revisions });
  const readiness = schedulerReadiness({ logRoot: native.logRoot, botId: bot, jobId: probeJob });

  function validate(document: string) {
    const runtime = JSON.parse(document);
    const revision = runtime.revision;
    if (!revisions.includes(revision) || !runtime.jobs?.some((job: Record<string, unknown>) =>
      job.id === probeJob && job.bot_id === bot && job.deployment_id === deploymentId &&
      job.release_revision === revision)) throw new Error("Invalid native readiness job");
  }

  return {
    async validate(document: string) { validate(document); },
    async reload(path: string, revision: string) {
      const document = await readFile(path, "utf8");
      validate(document);
      if (JSON.parse(document).revision !== revision) throw new Error("Native runtime revision changed");
      const since = Date.now();
      await pin({ bot, deployment: deploymentId, tenant }, join(tenant, "releases", revision, "source"), revision);
      await readiness(path, revision, since);
    },
  };
}
