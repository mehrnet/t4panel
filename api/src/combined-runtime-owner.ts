import { lstat, readFile, readdir } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import type { nginxRuntimeOwner } from "./nginx-runtime-owner.js";
import type { runtimeConfig } from "./runtime-config.js";

type Document = Awaited<ReturnType<typeof runtimeConfig>>;

interface TenantSettings {
  tenant: string;
  uid: number;
  gid: number;
}

export function combinedRuntimeOwner(
  web: ReturnType<typeof nginxRuntimeOwner>,
  settings: TenantSettings,
  verifyScheduler: (path: string, revision: string, since: number) => Promise<void>,
) {
  if (resolve(settings.tenant) !== settings.tenant || !Number.isSafeInteger(settings.uid) ||
      !Number.isSafeInteger(settings.gid) || settings.uid < 1 || settings.gid < 1) {
    throw new Error("Invalid tenant settings");
  }
  return {
    async validate(document: string) {
      await verifyLayout(JSON.parse(document) as Document, settings);
      await web.validate(document);
    },
    async reload(path: string, revision: string) {
      const document = JSON.parse(await readFile(path, "utf8")) as Document;
      if (document.revision !== revision) throw new Error("Runtime revision changed");
      await verifyLayout(document, settings);
      const since = Date.now();
      await web.reload(path, revision);
      if (document.jobs.length) await verifyScheduler(path, revision, since);
    },
  };
}

async function verifyLayout(document: Document, { tenant, uid, gid }: TenantSettings) {
  const { revision, runtime, web, jobs } = document;
  if (!/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(revision) || runtime !== join(tenant, "runtime") ||
      !Array.isArray(jobs)) throw new Error("Invalid runtime layout");
  const release = join(tenant, "releases", revision);
  const source = join(release, "source");
  for (const dir of [tenant, dirname(release), release]) await checkSource(dir, uid, gid, true);
  const privateDirectory = await lstat(runtime);
  if (!privateDirectory.isDirectory() || privateDirectory.uid !== uid || privateDirectory.gid !== gid ||
      (privateDirectory.mode & 0o7777) !== 0o700) throw new Error("Unsafe runtime permissions");
  await checkTree(source, uid, gid);
  await checkEntrypoint(web.SCRIPT_FILENAME, source);
  for (const job of jobs) {
    if (job.instance_dir !== runtime || job.release_dir !== source ||
        !job.socket.startsWith("/") || !(await lstat(job.socket)).isSocket()) {
      throw new Error("Invalid scheduler target");
    }
    await checkEntrypoint(job.script_filename, source);
  }
}

async function checkEntrypoint(file: string, source: string) {
  if (typeof file !== "string" || resolve(file) !== file || !file.startsWith(source + "/") ||
      !file.endsWith(".php") || !(await lstat(file)).isFile()) throw new Error("Invalid worker entrypoint");
}

async function checkSource(path: string, uid: number, gid: number, directory: boolean) {
  const info = await lstat(path);
  if ((directory ? !info.isDirectory() : !info.isFile()) || info.uid === uid || info.gid !== gid ||
      (info.mode & 0o7777) !== (directory ? 0o750 : 0o440)) {
    throw new Error("Unsafe release permissions");
  }
}

async function checkTree(path: string, uid: number, gid: number) {
  await checkSource(path, uid, gid, true);
  for (const entry of await readdir(path, { withFileTypes: true })) {
    if (entry.isDirectory()) await checkTree(join(path, entry.name), uid, gid);
    else await checkSource(join(path, entry.name), uid, gid, false);
  }
}
