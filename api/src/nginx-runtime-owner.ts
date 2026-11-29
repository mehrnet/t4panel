import { execFile } from "node:child_process";
import { mkdtemp, readFile, rename, rm, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { setTimeout } from "node:timers/promises";
import { promisify } from "node:util";

const command = promisify(execFile);
const safePath = /^\/(?:[A-Za-z0-9_.-]+\/)*[A-Za-z0-9_.-]+$/;

interface Settings {
  prefix: string;
  tenant: string;
  socket: string;
  port: number;
  nginx?: string;
}

function render(settings: Settings, document: string) {
  const data = JSON.parse(document);
  const revision = data?.revision;
  const file = data?.web?.SCRIPT_FILENAME;
  const release = join(settings.tenant, "releases", revision + "", "source") + "/";
  if (typeof revision !== "string" || !/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(revision) ||
      typeof file !== "string" || !safePath.test(file) || resolve(file) !== file ||
      !file.startsWith(release) || !file.endsWith(".php")) {
    throw new Error("Invalid pinned FastCGI path");
  }
  return `pid nginx.pid;
error_log stderr;
events {}
http {
  access_log off;
  server {
    listen 127.0.0.1:${settings.port};
    location = / {
      add_header X-T4panel-Revision ${revision};
      fastcgi_hide_header X-T4panel-Revision;
      fastcgi_param SCRIPT_FILENAME ${file};
      fastcgi_param REQUEST_METHOD $request_method;
      fastcgi_param REDIRECT_STATUS 200;
      fastcgi_pass unix:${settings.socket};
    }
    location / { return 404; }
  }
}
`;
}

export function nginxRuntimeOwner(settings: Settings) {
  if (![settings.prefix, settings.tenant, settings.socket].every((path) => safePath.test(path) && resolve(path) === path)
      || !Number.isInteger(settings.port) || settings.port < 1024 || settings.port > 65535) {
    throw new Error("Invalid isolated Nginx settings");
  }
  const nginx = (path: string, ...args: string[]) => command(settings.nginx ?? "nginx",
    ["-p", settings.prefix + "/", "-c", path, ...args], { timeout: 5000 });
  const installed = join(settings.prefix, "nginx.conf");
  async function configure(document: string, publish: boolean) {
    const stage = await mkdtemp(join(settings.prefix, ".nginx-"));
    try {
      const candidate = join(stage, "nginx.conf");
      await writeFile(candidate, render(settings, document), { mode: 0o600 });
      await nginx(candidate, "-t");
      if (publish) await rename(candidate, installed);
    } finally {
      await rm(stage, { recursive: true, force: true });
    }
  }
  return {
    validate: (document: string) => configure(document, false),
    async reload(path: string, revision: string) {
      await configure(await readFile(path, "utf8"), true);
      await nginx(installed, "-s", "reload");
      await verifyServing(settings.port, revision);
    },
  };
}

async function verifyServing(port: number, revision: string) {
  for (let attempt = 0; attempt < 20; attempt++) {
    const response = await fetch(`http://127.0.0.1:${port}/`, {
      redirect: "error", signal: AbortSignal.timeout(500),
    }).catch(() => null);
    if (response) {
      await response.body?.cancel();
      if (response.ok && response.headers.get("x-t4panel-revision") === revision) return;
    }
    await setTimeout(100);
  }
  throw new Error("Nginx did not serve the requested revision");
}
