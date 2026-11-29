import { readFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { overlayZoneScheduler } from "./zone-scheduler-overlay.js";

type Scope = Parameters<typeof overlayZoneScheduler>[1];
type Runtime = Parameters<typeof overlayZoneScheduler>[2];
type Scheduler = Parameters<typeof overlayZoneScheduler>[0];

const socketMap = "    map $host $tenant_socket {";
const legacyRoot = "        set $tenant_root /var/lib/botsaz-zone/tenants/$event_bot/public;";

function scopedNginx(config: string, scope: Scope, runtime: Runtime) {
  const root = join(scope.tenant, "releases", runtime.revision, "source");
  if (!/^\/[A-Za-z0-9_./-]+$/.test(root) || resolve(root) !== root ||
      !runtime.web.SCRIPT_FILENAME.startsWith(root + "/")) {
    throw new Error("Invalid scoped web root");
  }
  if (config.split(socketMap).length !== 2 || config.split(legacyRoot).length !== 2 ||
      config.includes("$t4panel_tenant_root")) throw new Error("Unsupported generated Nginx layout");
  const map = `    map $event_bot $t4panel_tenant_root {
        default /var/lib/botsaz-zone/tenants/$event_bot/public;
        ${scope.bot} ${root};
    }
`;
  return config.replace(socketMap, () => map + socketMap)
    .replace(legacyRoot, () => "        set $tenant_root $t4panel_tenant_root;");
}

interface ZoneServices {
  applyPinnedSource?(scope: Scope, source: string, revision: string): Promise<void>;
  generated(): Promise<{ nginx: string; scheduler: Scheduler }>;
  validateNginx(config: string): Promise<void>;
  applyNginx(config: string, revision: string): Promise<void>;
  applyScheduler(config: Scheduler, revision: string): Promise<void>;
}

export function zoneRuntimeOwner(scope: Scope, services: ZoneServices) {
  async function prepare(document: string) {
    const runtime = JSON.parse(document) as Runtime;
    const original = await services.generated();
    const scheduler = overlayZoneScheduler(original.scheduler, scope, runtime);
    const nginx = scopedNginx(original.nginx, scope, runtime);
    await services.validateNginx(nginx);
    return { nginx, scheduler, revision: runtime.revision,
      source: join(scope.tenant, "releases", runtime.revision, "source") };
  }
  return {
    async validate(document: string) { await prepare(document); },
    async reload(path: string, revision: string) {
      const candidate = await prepare(await readFile(path, "utf8"));
      if (candidate.revision !== revision) throw new Error("Published runtime changed");
      await services.applyPinnedSource?.(scope, candidate.source, revision);
      await services.applyNginx(candidate.nginx, revision);
      await services.applyScheduler(candidate.scheduler, revision);
    },
  };
}
