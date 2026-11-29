import { mkdir, open, readFile, rename, rm, rmdir } from "node:fs/promises";
import { dirname, join } from "node:path";

interface RuntimeOwner {
  validate(document: string): Promise<void>;
  // Apply the published document and verify its serving revision. Safe to repeat.
  reload(path: string, revision: string): Promise<void>;
}

function revisionOf(document: string) {
  const value: unknown = JSON.parse(document)?.revision;
  if (typeof value !== "string" || !/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(value)) {
    throw new Error("Invalid runtime revision");
  }
  return value;
}

async function replace(lock: string, path: string, content: string) {
  const pending = join(lock, "pending");
  const handle = await open(pending, "wx", 0o600);
  try {
    await handle.writeFile(content);
    await handle.sync();
  } finally {
    await handle.close();
  }
  await rename(pending, path);
  await syncDirectory(dirname(path));
}

async function withSwitchLock<T>(tenant: string, run: (lock: string) => Promise<T>) {
  const lock = join(tenant, ".activation-lock");
  await mkdir(lock, { mode: 0o700 });
  try {
    return await run(lock);
  } finally {
    await rm(join(lock, "pending"), { force: true });
    await rmdir(lock);
  }
}

const journalName = ".runtime-rollback.json";

async function syncDirectory(path: string) {
  const directory = await open(path, "r");
  try {
    await directory.sync();
  } finally {
    await directory.close();
  }
}

export async function assertRuntimeRecovered(tenant: string) {
  const journal = await readFile(join(tenant, journalName), "utf8").catch((error: NodeJS.ErrnoException) => {
    if (error.code !== "ENOENT") throw error;
    return null;
  });
  if (journal !== null) throw new Error("Runtime recovery required");
}

async function restore(tenant: string, lock: string, owner: RuntimeOwner) {
  const journal = join(tenant, journalName);
  const previous = await readFile(journal, "utf8");
  const revision = revisionOf(previous);
  await owner.validate(previous);
  const published = join(tenant, "runtime.json");
  await replace(lock, published, previous);
  await owner.reload(published, revision);
  await rm(journal);
  await syncDirectory(tenant);
}

export async function recoverRuntimeSwitch(tenant: string, owner: RuntimeOwner) {
  await withSwitchLock(tenant, (lock) => restore(tenant, lock, owner));
}

export async function switchRuntime(
  tenant: string, candidate: string, expectedRevision: string, owner: RuntimeOwner,
) {
  const revision = revisionOf(candidate);
  await withSwitchLock(tenant, async (lock) => {
    const published = join(tenant, "runtime.json");
    const journal = join(tenant, journalName);
    await assertRuntimeRecovered(tenant);
    const previous = await readFile(published, "utf8");
    if (revisionOf(previous) !== expectedRevision) throw new Error("Published revision changed");
    await owner.validate(candidate);
    await replace(lock, journal, previous);
    try {
      await replace(lock, published, candidate);
      await owner.reload(published, revision);
    } catch (error) {
      try {
        await rm(join(lock, "pending"), { force: true });
        await restore(tenant, lock, owner);
      } catch (recoveryError) {
        throw new AggregateError([error, recoveryError], "Runtime recovery required");
      }
      throw error;
    }
    await rm(journal);
    await syncDirectory(tenant);
  });
}
