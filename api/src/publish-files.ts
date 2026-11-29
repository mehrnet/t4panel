import { createHash } from "node:crypto";
import { constants } from "node:fs";
import { chmod, mkdir, mkdtemp, open, rename, rm, writeFile } from "node:fs/promises";
import { dirname, join, resolve, sep } from "node:path";
import { validSourcePath } from "./file-path.js";

export interface Deployment {
  bot_id: string;
  release_dir: string;
  instance_dir: string;
}

export interface ReviewedFile {
  path: string;
  origin: "shared" | "private";
  sha256: string;
}

export async function reviewedBytes(source: string, hash: string) {
  const handle = await open(source, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    if (!(await handle.stat()).isFile()) throw new Error("Expected a source file");
    const buffer = Buffer.alloc(65537);
    let size = 0;
    while (size < buffer.length) {
      const { bytesRead } = await handle.read(buffer, size, buffer.length - size, null);
      if (!bytesRead) break;
      size += bytesRead;
    }
    const data = buffer.subarray(0, size);
    if (size > 65536 || createHash("sha256").update(data).digest("hex") !== hash) {
      throw new Error("Source exceeds the preview limit or differs from reviewed content");
    }
    new TextDecoder("utf-8", { fatal: true }).decode(data);
    return data;
  } finally {
    await handle.close();
  }
}

export async function publishFiles(
  root: string, stateRoot: string, botId: string, deployment: Deployment, reviewed: ReviewedFile[],
) {
  if (!/^[1-9][0-9]{0,19}$/.test(botId) || deployment.bot_id !== botId || reviewed.length > 100 ||
      resolve(deployment.instance_dir) !== resolve(stateRoot, "tenants", botId) ||
      !resolve(deployment.release_dir).startsWith(resolve(stateRoot, "releases") + sep)) {
    throw new Error("Invalid deployment metadata");
  }
  const staged = await mkdtemp(join(root, ".reviewed-"));
  try {
    const manifest = new Map<string, string>();
    for (const { path, origin, sha256 } of reviewed) {
      if (!validSourcePath(path) || manifest.has(path) || !["shared", "private"].includes(origin)) {
        throw new Error("Invalid reviewed entry");
      }
      const source = origin === "shared" ? deployment.release_dir : deployment.instance_dir;
      const data = await reviewedBytes(join(source, path), sha256);
      const destination = join(staged, origin, path);
      await mkdir(dirname(destination), { recursive: true });
      await writeFile(destination, data, { mode: 0o640 });
      manifest.set(path, origin);
    }
    await writeFile(join(staged, "manifest.json"), JSON.stringify(Object.fromEntries(manifest)), { mode: 0o640 });
    await chmod(staged, 0o750);
    await rename(staged, join(root, botId));
  } finally {
    await rm(staged, { recursive: true, force: true });
  }
}
