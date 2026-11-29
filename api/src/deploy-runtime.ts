import { join, resolve } from "node:path";
import { validateSource } from "./activate-release.js";
import { materializeRelease } from "./materialize-release.js";
import { prepareRuntime } from "./publish-runtime.js";
import { provisionRuntimePermissions } from "./runtime-permissions.js";
import { releaseManifest } from "./release-manifest.js";
import { switchRuntime } from "./runtime-switch.js";

type Projection = Parameters<typeof prepareRuntime>[0];

export async function deployRuntime(options: Projection & {
  shared: string; expectedPublished: string; uid: number; gid: number;
  operatorReviewedRevision: string;
  router?: Parameters<typeof provisionRuntimePermissions>[4];
}, owner: Parameters<typeof switchRuntime>[3]) {
  const { bot, repositories, output, expectedRevision, expectedPublished, uid, gid } = options;
  if (!/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(expectedPublished)) {
    throw new Error("Expected a published baseline revision");
  }
  if (typeof expectedRevision !== "string" || options.operatorReviewedRevision !== expectedRevision) {
    throw new Error("Runtime deployment requires operator review of the exact revision");
  }
  const manifest = releaseManifest(repositories, bot, expectedRevision);
  const tenant = resolve(output, bot);
  const release = join(tenant, "releases", expectedRevision);
  try {
    await materializeRelease(options, bot, expectedRevision);
  } catch (error) {
    const code = (error as NodeJS.ErrnoException).code;
    if (code !== "EEXIST" && code !== "ENOTEMPTY") throw error;
  }
  const candidate = await prepareRuntime(options, { active: expectedRevision, previous: expectedPublished });
  await validateSource(release, manifest, [options.webEntrypoint, ...options.jobs.map((job) => job.entrypoint)]);
  await provisionRuntimePermissions(tenant, expectedRevision, uid, gid, options.router);
  await switchRuntime(tenant, candidate, expectedPublished, owner);
}
