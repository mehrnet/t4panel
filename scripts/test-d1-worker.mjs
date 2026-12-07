/** Run the ownership candidate against a local Wrangler D1 binding on CI. */
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";

const binary = process.argv[2];
if (!binary) throw new Error("usage: node scripts/test-d1-worker.mjs WRANGLER_BINARY");
const root = await mkdtemp(join(tmpdir(), "t4panel-d1-runtime-"));
let child;
let output = "";
try {
  const reservation = createServer();
  await new Promise((resolveListen, reject) => reservation.once("error", reject).listen(0, "127.0.0.1", resolveListen));
  const port = reservation.address().port;
  await new Promise((resolveClose, reject) => reservation.close((error) => error ? reject(error) : resolveClose()));
  const config = join(root, "wrangler.json");
  const files = ["0001_browser_access.sql", "0002_zone_inventory.sql", "0003_bot_username.sql",
    "0004_runtime_ownership_candidate.sql", "0005_runtime_ownership_guard.sql", "0006_runtime_ownership_source.sql"];
  const migrations = await Promise.all(files.map((file) => readFile(resolve("api/migrations", file), "utf8")));
  const schema = migrations.flatMap((sql) => sql.replace(/^--.*$/gm, "").split(";").map((part) => part.trim()).filter(Boolean));
  await writeFile(config, JSON.stringify({
    name: "t4panel-d1-local-test", main: resolve("api/fixtures/ownership-d1-worker.ts"),
    compatibility_date: "2026-11-24", workers_dev: false,
    vars: { SCHEMA: JSON.stringify(schema) },
    d1_databases: [{ binding: "DB", database_name: "isolated", database_id: "00000000-0000-0000-0000-000000000001" }],
  }));
  const env = { ...process.env, CI: "1", NO_COLOR: "1" };
  for (const name of Object.keys(env)) if (/^(?:CLOUDFLARE_|CF_)/.test(name)) delete env[name];
  child = spawn(binary, ["dev", "--config", config, "--local", "--ip", "127.0.0.1", "--port", String(port),
    "--persist-to", join(root, "state")], { env, detached: true, stdio: ["ignore", "pipe", "pipe"] });
  const collect = (data) => { output = (output + data.toString()).slice(-32000); };
  child.stdout.on("data", collect);
  child.stderr.on("data", collect);
  child.on("error", (error) => { output += String(error); });
  const origin = `http://127.0.0.1:${port}`;
  const deadline = Date.now() + 90000;
  let ready = false;
  while (Date.now() < deadline && child.exitCode === null && child.signalCode === null) {
    try { if ((await fetch(origin + "/health", { signal: AbortSignal.timeout(1000) })).ok) { ready = true; break; } }
    catch { /* The local worker has not started yet. */ }
    await delay(250);
  }
  if (!ready) throw new Error("local D1 worker did not start: " + output);
  const response = await fetch(origin + "/exercise", { signal: AbortSignal.timeout(30000) });
  const result = await response.json();
  assert.equal(response.status, 200, JSON.stringify(result));
  assert.deepEqual(result, { ok: true });
  console.log("local Workers/D1 ownership batch, rollback and concurrent activation passed");
} finally {
  if (child?.pid && child.exitCode === null) {
    try { process.kill(-child.pid, "SIGTERM"); } catch { /* Already exited. */ }
    await Promise.race([new Promise((resolveExit) => child.once("exit", resolveExit)), delay(3000)]);
    try { process.kill(-child.pid, "SIGKILL"); } catch { /* Already exited. */ }
  }
  await rm(root, { recursive: true, force: true });
}
