import assert from "node:assert/strict";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { schedulerReadiness } from "../dist/scheduler-readiness.js";

test("readiness accepts only fresh successful evidence for the configured job and release", async () => {
  const root = await mkdtemp(join(tmpdir(), "t4panel-readiness-"));
  try {
    const botId = "101", jobId = "probe", revision = "a".repeat(40);
    const runtime = join(root, "runtime.json");
    const since = Date.now() - 5000;
    const time = new Date(since + 1000).toISOString();
    const run = { bot_id: botId, job_id: jobId, deployment_id: "fixture", release_revision: revision,
      ok: true, timeout: false, run_id: "run", started_at: time, finished_at: time };
    await writeFile(runtime, JSON.stringify({ revision,
      jobs: [{ bot_id: botId, id: jobId, deployment_id: "fixture", release_revision: revision }] }));
    await mkdir(join(root, botId));
    const file = join(root, botId, "runs-" + new Date().toISOString().slice(0, 10) + ".jsonl");
    const probe = schedulerReadiness({ logRoot: root, botId, jobId, timeoutMs: 25 });
    const invalid = [{ bot_id: "102" }, { deployment_id: "other" }, { job_id: "other" },
      { release_revision: "b".repeat(40) }, { ok: false }, { timeout: true },
      { started_at: new Date(since).toISOString() }];
    await writeFile(file, invalid.map((entry) => JSON.stringify({ ...run, ...entry })).join("\n") + "\n" + JSON.stringify(run));
    await assert.rejects(probe(runtime, revision, since), /No fresh successful/);
    await writeFile(file, "{broken}\n" + JSON.stringify(run) + "\n");
    await probe(runtime, revision, since);
    await assert.rejects(probe(runtime, "b".repeat(40), since), /outside the selected revision/);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});
