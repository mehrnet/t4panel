import assert from "node:assert/strict";
import test from "node:test";
import { overlayZoneScheduler } from "../dist/zone-scheduler-overlay.js";

test("zone overlay pins only the selected bot and preserves scheduling and peer settings", () => {
  const bot = "8863203143", deployment = "pilot", tenant = "/srv/t4panel/" + bot;
  const original = { id: bot + "-renew", bot_id: bot, deployment_id: deployment, script: "cron/run.php",
    script_filename: "/srv/legacy/cron/run.php", release_dir: "/srv/legacy",
    socket: "/run/fpm/pilot.sock", schedule: "0 * * * *", timeout_seconds: 42 };
  const peer = { ...original, id: "peer-renew", bot_id: "8973044179", deployment_id: "peer" };
  const legacy = { max_concurrency: 32, log_dir: "/srv/logs", jobs: [original, peer] };
  const scope = { bot, tenant, deployment };
  const build = (revision) => {
    const source = tenant + "/releases/" + revision + "/source";
    const runtime = tenant + "/runtime";
    return { revision, runtime, jobs: [{ ...original, release_revision: revision,
      instance_dir: runtime, release_dir: source, script_filename: source + "/cron/run.php",
      schedule: "", timeout_seconds: 10 }] };
  };
  const candidate = build("a".repeat(40));
  const result = overlayZoneScheduler(legacy, scope, candidate);
  assert.equal(result.jobs[0].script_filename, candidate.jobs[0].script_filename);
  assert.equal(result.jobs[0].schedule, original.schedule);
  assert.equal(result.jobs[0].timeout_seconds, 42);
  assert.equal(result.jobs[1], peer);
  assert.equal(result.log_dir, legacy.log_dir);
  assert.equal(original.script_filename, "/srv/legacy/cron/run.php");
  const rollback = build("b".repeat(40));
  assert.equal(overlayZoneScheduler(result, scope, rollback).jobs[0].release_revision, rollback.revision);
  assert.throws(() => overlayZoneScheduler(legacy, scope, { ...candidate, jobs: [] }), /inventory differs/);
  assert.throws(() => overlayZoneScheduler(legacy, scope, { ...candidate,
    jobs: [{ ...candidate.jobs[0], socket: peer.socket + ".other" }] }), /Invalid scheduler job/);
});

test("reconciliation reapplies to fresh controller output and restores the latest legacy config", async () => {
  const { mkdtemp, readFile, rm, writeFile } = await import("node:fs/promises");
  const { join } = await import("node:path");
  const { tmpdir } = await import("node:os");
  const { reconcileZoneScheduler } = await import("../dist/reconcile-zone-scheduler.js");
  const root = await mkdtemp(join(tmpdir(), "t4panel-reconcile-"));
  try {
    const bot = "8863203143", deployment = "pilot", tenant = join(root, bot);
    const generated = join(root, "generated.json"), published = join(root, "scheduler.json");
    const runtime = join(root, "runtime.json"), revision = "a".repeat(40);
    const original = { id: bot + "-renew", bot_id: bot, deployment_id: deployment, script: "cron/run.php",
      script_filename: "/srv/legacy/cron/run.php", release_dir: "/srv/legacy", socket: "/run/fpm/pilot.sock" };
    const peer = { ...original, id: "peer", bot_id: "8973044179", deployment_id: "peer", every_seconds: 60 };
    const source = join(tenant, "releases", revision, "source");
    const selection = { revision, runtime: join(tenant, "runtime"), jobs: [{ ...original,
      release_revision: revision, instance_dir: join(tenant, "runtime"),
      release_dir: source, script_filename: join(source, original.script) }] };
    await writeFile(runtime, JSON.stringify(selection));
    const options = { generated, published, runtime, scope: { bot, deployment, tenant } };
    await writeFile(generated, JSON.stringify({ jobs: [original, peer], tick_seconds: 2 }));
    await reconcileZoneScheduler(options);
    const updated = JSON.stringify({ jobs: [original, { ...peer, every_seconds: 90 }], tick_seconds: 3 });
    await writeFile(generated, updated);
    await reconcileZoneScheduler(options);
    const good = await readFile(published, "utf8");
    const parsed = JSON.parse(good);
    assert.equal(parsed.jobs[0].release_revision, revision);
    assert.equal(parsed.jobs[1].every_seconds, 90);
    assert.equal(parsed.tick_seconds, 3);
    await writeFile(generated, JSON.stringify({ jobs: [peer] }));
    await assert.rejects(reconcileZoneScheduler(options), /inventory differs/);
    assert.equal(await readFile(published, "utf8"), good);
    await writeFile(generated, updated);
    await reconcileZoneScheduler({ ...options, runtime: null });
    assert.equal(await readFile(published, "utf8"), updated);
    assert.equal(await readFile(generated, "utf8"), updated);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("paired owner restores both consumers after a partial reload and keeps regenerated peers", async () => {
  const { mkdtemp, readFile, rm, writeFile } = await import("node:fs/promises");
  const { join } = await import("node:path");
  const { tmpdir } = await import("node:os");
  const { zoneRuntimeOwner } = await import("../dist/zone-runtime-owner.js");
  const { switchRuntime } = await import("../dist/runtime-switch.js");
  const root = await mkdtemp(join(tmpdir(), "t4panel-paired-"));
  const tenant = join(root, "8863203143");
  await (await import("node:fs/promises")).mkdir(tenant);
  try {
    const bot = "8863203143", deployment = "pilot";
    const baseline = "a".repeat(40), candidate = "b".repeat(40);
    const original = { id: bot + "-renew", bot_id: bot, deployment_id: deployment,
      script: "index.php", script_filename: "/srv/legacy/index.php", release_dir: "/srv/legacy",
      socket: "/run/fpm/pilot.sock", schedule: "0 * * * *" };
    const peer = { ...original, id: "peer", bot_id: "8973044179", deployment_id: "peer" };
    const nginx = "    map $host $tenant_socket {\n        peer.example unix:/run/peer.sock;\n    }\n"
      + "        set $tenant_root /var/lib/botsaz-zone/tenants/$event_bot/public;";
    const doc = (revision) => {
      const runtime = join(tenant, "runtime"), source = join(tenant, "releases", revision, "source");
      const filename = join(source, original.script);
      return JSON.stringify({ revision, runtime, web: { SCRIPT_FILENAME: filename },
        jobs: [{ ...original, release_revision: revision, instance_dir: runtime,
          release_dir: source, script_filename: filename }] });
    };
    const { pinnedStateWriter } = await import("../dist/pinned-state.js");
    const stateFile = join(tenant, bot + ".json");
    const peerFile = join(tenant, peer.bot_id + ".json");
    const state = { bot_id: bot, deployment_id: deployment, config: { fixture: true } };
    await writeFile(stateFile, JSON.stringify(state));
    await writeFile(peerFile, JSON.stringify(peer));
    let workerReloads = 0;
    const writePin = pinnedStateWriter(tenant, async () => { workerReloads++; });
    const published = join(tenant, "runtime.json");
    await writeFile(published, doc(baseline));
    const applied = [];
    let generation = 0;
    const owner = zoneRuntimeOwner({ bot, deployment, tenant }, {
      async generated() { return { nginx, scheduler: { jobs: [original, { ...peer, generation }] } }; },
      async validateNginx(config) {
        assert.match(config, /default \/var\/lib\/botsaz-zone\/tenants\/\$event_bot\/public/);
        assert.ok(config.includes("peer.example unix:/run/peer.sock;"));
      },
      async applyPinnedSource(scope, source, revision) {
        assert.equal(scope.bot, bot);
        assert.equal(source, join(tenant, "releases", revision, "source"));
        await writePin(scope, source, revision);
        applied.push(["source", revision]);
      },
      async applyNginx(config, revision) {
        assert.ok(config.includes(bot + " " + join(tenant, "releases", revision, "source")));
        applied.push(["web", revision]);
      },
      async applyScheduler(config, revision) {
        assert.equal(config.jobs[0].release_revision, revision);
        assert.equal(config.jobs[0].schedule, original.schedule);
        assert.deepEqual(config.jobs[1], { ...peer, generation });
        applied.push(["scheduler", revision]);
        if (revision === candidate) {
          generation++;
          throw new Error("scheduler reload failed");
        }
      },
    });
    await assert.rejects(switchRuntime(tenant, doc(candidate), baseline, owner), /scheduler reload failed/);
    assert.deepEqual(applied, [["source", candidate], ["web", candidate], ["scheduler", candidate], ["source", baseline], ["web", baseline], ["scheduler", baseline]]);
    assert.equal(workerReloads, 2);
    assert.deepEqual(JSON.parse(await readFile(stateFile, "utf8")), {
      ...state, pinned_source: join(tenant, "releases", baseline, "source"),
    });
    assert.equal(await readFile(peerFile, "utf8"), JSON.stringify(peer));
    assert.equal(await readFile(published, "utf8"), doc(baseline));
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});
