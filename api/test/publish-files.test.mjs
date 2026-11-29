import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { publishFiles } from "../dist/publish-files.js";

test("publishes only reviewed bytes with their selected origins", async () => {
  const root = await mkdtemp(join(tmpdir(), "t4panel-review-"));
  try {
    const shared = join(root, "releases", "fixture");
    const privateDir = join(root, "tenants", "101");
    const output = join(root, "output");
    for (const path of [shared, privateDir, output]) await mkdir(path, { recursive: true });
    await writeFile(join(shared, "index.php"), "upstream");
    await writeFile(join(privateDir, "index.php"), "approved");
    const deployment = { bot_id: "101", release_dir: shared, instance_dir: privateDir };
    const reviewed = { path: "index.php", origin: "private", sha256: createHash("sha256").update("approved").digest("hex") };
    await assert.rejects(publishFiles(output, root, "101", deployment, [{ ...reviewed, origin: "shared" }]));
    await assert.rejects(publishFiles(output, root, "102", deployment, [reviewed]));
    await publishFiles(output, root, "101", deployment, [reviewed]);
    assert.equal(await readFile(join(output, "101", "private", "index.php"), "utf8"), "approved");
    assert.deepEqual(JSON.parse(await readFile(join(output, "101", "manifest.json"), "utf8")), { "index.php": "private" });
  } finally {
    await rm(root, { recursive: true });
  }
});
