import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { chmod, chown, lstat, mkdir, readdir } from "node:fs/promises";
import { join, resolve } from "node:path";

const command = promisify(execFile);

interface RouterAccess {
  uid: number;
  publicFiles: string[];
}

export async function provisionRuntimePermissions(
  tenant: string, revision: string, uid: number, gid: number, router?: RouterAccess,
) {
  if (tenant === "/" || resolve(tenant) !== tenant || !/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(revision)
      || ![uid, gid, ...(router ? [router.uid] : [])].every((id) => Number.isSafeInteger(id) && id > 0 && id < 0xffffffff)
      || process.geteuid?.() !== 0) throw new Error("Invalid runtime provisioning settings");

  const releases = join(tenant, "releases");
  const release = join(releases, revision);
  const source = join(release, "source");
  const runtime = join(tenant, "runtime");

  for (const path of [tenant, releases, release]) await managedEntry(path, true);
  const entries = await sourceEntries(source);
  const files = router ? publicFiles(source, entries, router, uid) : new Set<string>();
  if (!(await lstat(runtime).catch((error: NodeJS.ErrnoException) => {
    if (error.code !== "ENOENT") throw error;
    return null;
  }))) await mkdir(runtime, { mode: 0o700 });
  const state = await lstat(runtime);
  if (!state.isDirectory() || ![0, uid].includes(state.uid) ||
      (state.uid === uid && state.gid !== gid) ||
      (state.uid === 0 && (await readdir(runtime)).length !== 0)) {
    throw new Error("Unexpected runtime ownership");
  }

  for (const { path, directory } of entries) {
    await chown(path, 0, gid);
    await chmod(path, directory ? 0o750 : 0o440);
    if (router) await routerAcl(path, router.uid, directory, files.has(path));
  }
  for (const path of [release, releases, tenant]) {
    await chown(path, 0, gid);
    await chmod(path, 0o750);
    if (router) await routerAcl(path, router.uid, true, false);
  }
  await chmod(runtime, 0o700);
  await chown(runtime, uid, gid);
}

async function managedEntry(path: string, directory: boolean) {
  const info = await lstat(path);
  if (info.uid !== 0 || (info.mode & 0o022) !== 0 ||
      (directory ? !info.isDirectory() : !info.isFile() || info.nlink !== 1)) {
    throw new Error("Unmanaged release entry");
  }
}

async function sourceEntries(path: string) {
  await managedEntry(path, true);
  const entries = [{ path, directory: true }];
  for (const entry of await readdir(path, { withFileTypes: true })) {
    const child = join(path, entry.name);
    if (entry.isDirectory()) entries.push(...await sourceEntries(child));
    else {
      await managedEntry(child, false);
      entries.push({ path: child, directory: false });
    }
  }
  return entries;
}

function publicFiles(
  source: string, entries: Awaited<ReturnType<typeof sourceEntries>>, router: RouterAccess, uid: number,
) {
  if (router.uid === uid || !Array.isArray(router.publicFiles)) throw new Error("Invalid router settings");
  const regularFiles = new Set(entries.filter(({ directory }) => !directory).map(({ path }) => path));
  return new Set(router.publicFiles.map((file) => {
    if (typeof file !== "string" || file.split("/").some((part) => !part || part.startsWith(".")) ||
        /\.(?:php[0-9]*|phtml|phar)(?:\.|$)/i.test(file)) {
      throw new Error("Invalid public release path");
    }
    const path = join(source, file);
    if (!regularFiles.has(path)) throw new Error("Public release file missing");
    return path;
  }));
}

async function routerAcl(path: string, uid: number, directory: boolean, publicFile: boolean) {
  const owner = directory ? "rwx" : "r--";
  const group = directory ? "r-x" : "r--";
  const access = directory ? "--x" : publicFile ? "r--" : "---";
  await command("/usr/bin/setfacl", ["--set", `u::${owner},u:${uid}:${access},g::${group},o::---`, "--", path],
    { timeout: 5000 });
}
