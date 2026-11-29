import assert from "node:assert/strict";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { controllerPin } from "../dist/controller-pin.js";

test("native controller pin forwards the exact expected pin and native endpoint", async () => {
  const root = await mkdtemp(join(tmpdir(), "t4panel-native-"));
  try {
    const bot = "8863203143";
    const tenant = join(root, bot);
    const scope = { bot, deployment: "fixture", tenant };
    const [base, next, unrelated] = ["a", "b", "c"].map((char) => char.repeat(40));
    const source = (revision) => join(tenant, "releases", revision, "source");
    await mkdir(join(root, "deployments"));
    const path = join(root, "deployments", bot + ".json");
    const state = (revision) => writeFile(path, JSON.stringify({
      bot_id: bot, deployment_id: scope.deployment, pinned_source: source(revision),
    }));
    await state(base);
    const binary = join(root, "controller");
    await writeFile(binary, "#!/bin/sh\nprintf '%s\\n' \"$@\" > \"$0.args\"\n", { mode: 0o700 });
    const endpoint = "https://zone.example";
    const pin = controllerPin(binary, root, { endpoint, revisions: [base, next] });
    await pin(scope, source(next), next);
    const sent = (await readFile(binary + ".args", "utf8")).trim().split("\n");
    assert.deepEqual(sent, ["pin-source", "--state-dir", root, "--bot", bot, "--deployment", "fixture",
      "--expected=" + source(base), "--source=" + source(next), "--endpoint-url", endpoint]);
    await state(unrelated);
    await assert.rejects(pin(scope, source(next), next), /outside the expected revision pair/);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});
