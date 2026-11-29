import assert from "node:assert/strict";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { recoverRuntimeSwitch, switchRuntime } from "../dist/runtime-switch.js";

test("runtime switch validates, restores on reload failure, and retries recovery", async () => {
  const tenant = await mkdtemp(join(tmpdir(), "t4panel-switch-"));
  try {
    const baseline = "a".repeat(40);
    const candidate = "b".repeat(40);
    const published = join(tenant, "runtime.json");
    const journal = join(tenant, ".runtime-rollback.json");
    const doc = (revision) => JSON.stringify({ revision });
    await writeFile(published, doc(baseline));
    let failCandidate = true;
    let failBaseline = false;
    let failValidation = true;
    const calls = [];
    const owner = {
      async validate(document) {
        if (failValidation && JSON.parse(document).revision === candidate) throw Error("validation failed");
      },
      async reload(path, revision) {
        assert.equal(JSON.parse(await readFile(path, "utf8")).revision, revision);
        calls.push(revision);
        if (revision === candidate ? failCandidate : failBaseline) throw Error("reload failed");
      },
    };
    await assert.rejects(switchRuntime(tenant, doc(candidate), baseline, owner), /validation failed/);
    assert.equal(await readFile(published, "utf8"), doc(baseline));
    assert.deepEqual(calls, []);
    failValidation = false;
    await assert.rejects(switchRuntime(tenant, doc(candidate), baseline, owner), /reload failed/);
    assert.deepEqual(calls, [candidate, baseline]);
    await assert.rejects(readFile(journal), { code: "ENOENT" });
    failBaseline = true;
    await assert.rejects(switchRuntime(tenant, doc(candidate), baseline, owner), /recovery required/);
    assert.equal(await readFile(journal, "utf8"), doc(baseline));
    await assert.rejects(switchRuntime(tenant, doc(candidate), baseline, owner), /recovery required/);
    failBaseline = false;
    await recoverRuntimeSwitch(tenant, owner);
    failCandidate = false;
    await switchRuntime(tenant, doc(candidate), baseline, owner);
    assert.equal(await readFile(published, "utf8"), doc(candidate));
    await assert.rejects(switchRuntime(tenant, doc(baseline), baseline, owner), /revision changed/);
    await switchRuntime(tenant, doc(baseline), candidate, owner);
    assert.equal(await readFile(published, "utf8"), doc(baseline));
  } finally {
    await rm(tenant, { recursive: true, force: true });
  }
});
