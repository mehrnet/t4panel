/** Test selective issuance against two disposable zone agents. */
import assert from "node:assert/strict";
import { createHash, createHmac } from "node:crypto";
import { spawn, spawnSync } from "node:child_process";
import { copyFile, chmod, chown, mkdir, mkdtemp, readFile, rm, unlink, writeFile } from "node:fs/promises";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { setTimeout as delay } from "node:timers/promises";
import worker from "../api/dist/browser-worker.js";

const bots = ["8863203143", "8973044179"], password = "a".repeat(64), token = "d".repeat(64);
const keys = { pizza: "b".repeat(64), pasta: "c".repeat(64) }, nativeFetch = globalThis.fetch;

async function port() {
  const server = createServer();
  await new Promise((ok, fail) => server.once("error", fail).listen(0, "127.0.0.1", ok));
  const value = server.address().port;
  await new Promise((ok, fail) => server.close((error) => error ? fail(error) : ok()));
  return value;
}

async function agent(binary, zone, epochRoot, gateRoot, revocationRoot) {
  const address = `127.0.0.1:${await port()}`;
  const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !name.startsWith("T4PANEL_AGENT_")));
  Object.assign(env, { T4PANEL_AGENT_LISTEN: address, T4PANEL_AGENT_TOKEN: token,
    T4PANEL_AGENT_ZONE: zone, T4PANEL_AGENT_GRANT_KEY: keys[zone],
    ...(epochRoot && { T4PANEL_AGENT_ACCESS_EPOCH_ROOT: epochRoot }),
    ...(gateRoot && { T4PANEL_AGENT_ACCESS_GATE_ROOT: gateRoot }),
    ...(revocationRoot && { T4PANEL_AGENT_REVOCATION_ROOT: revocationRoot }) });
  const child = spawn(binary, ["serve"], { env, uid: 65534, gid: 65534, stdio: ["ignore", "ignore", "pipe"] });
  let errors = "";
  child.stderr.on("data", (part) => { errors = (errors + part.toString()).slice(-4000); });
  const origin = `http://${address}`;
  for (let attempt = 0; attempt < 100; attempt++) {
    if (child.exitCode !== null || child.signalCode !== null) throw new Error("disposable agent exited: " + errors);
    try {
      const response = await nativeFetch(origin + "/v1/capabilities", {
        headers: { Authorization: "Bearer " + token }, signal: AbortSignal.timeout(500),
      });
      if (response.status === 200) return { child, origin };
    } catch { /* Wait for the loopback listener. */ }
    await delay(50);
  }
  child.kill("SIGKILL");
  throw new Error("disposable agent did not start");
}

async function stop(child) {
  if (!child || child.exitCode !== null || child.signalCode !== null) return;
  child.kill("SIGTERM");
  await Promise.race([new Promise((ok) => child.once("exit", ok)), delay(3000)]);
  if (child.exitCode === null && child.signalCode === null) child.kill("SIGKILL");
}

async function database() {
  const db = new DatabaseSync(":memory:");
  for (const migration of ["0001_browser_access.sql", "0002_zone_inventory.sql", "0003_bot_username.sql",
    "0004_runtime_ownership_candidate.sql"]) {
    db.exec(await readFile(new URL("../api/migrations/" + migration, import.meta.url), "utf8"));
  }
  for (const [index, bot] of bots.entries()) {
    db.prepare("INSERT INTO bot_credentials(bot,digest) VALUES(?,?)")
      .run(bot, createHash("sha256").update(password).digest("hex"));
    db.prepare("INSERT INTO bot_placements(bot,zone,status) VALUES(?,?,'live')").run(bot, index ? "pasta" : "pizza");
  }
  db.prepare("INSERT INTO runtime_ownership_candidate(bot,owner_zone,epoch,phase) VALUES(?,'pizza',5,'active')")
    .run(bots[0]);
  return db;
}

function login(env, bot) {
  return worker.fetch(new Request("https://t4panel-api.mehrnet.com/v1/bot-session", {
    method: "POST", headers: { Origin: "https://t4panel.mehrnet.com",
      Authorization: "Basic " + Buffer.from(bot + ":" + password).toString("base64") },
  }), env);
}

function read(origin, bot, accessToken) {
  return nativeFetch(`${origin}/v1/read-access/${bot}/files`, {
    headers: { Authorization: "Bearer " + accessToken }, signal: AbortSignal.timeout(5000),
  });
}

function signed(claims) {
  return claims + "." + createHmac("sha256", Buffer.from(keys.pizza, "hex")).update(claims).digest("hex");
}

function refresh(origin, accessToken) {
  return nativeFetch(origin + "/v1/session/refresh", {
    method: "POST", headers: { Authorization: "Bearer " + accessToken }, signal: AbortSignal.timeout(5000),
  });
}

async function checkRelocationPrerequisites(binary, epochs, gate, revocations) {
  const now = Math.floor(Date.now() / 1000);
  const transfer = signed(`relocate2:${bots[0]}:pizza:5:${now + 30}:${now + 28800}`);
  for (const [gateRoot, revocationRoot] of [[undefined, revocations], [gate, undefined]]) {
    const isolated = await agent(binary, "pizza", epochs, gateRoot, revocationRoot);
    try { assert.equal((await refresh(isolated.origin, transfer)).status, 401); }
    finally { await stop(isolated.child); }
  }
}

async function checkTransition(zones, epochFile, gate, revocations, enroll, old) {
  const now = Math.floor(Date.now() / 1000);
  const originalDeadline = Number(old.split(":")[4].split(".")[0]);
  const marker = join(dirname(epochFile), bots[0] + ".legacy");
  const saved = await readFile(marker, "utf8"), until = Number(saved.trim().split(" ")[1]);
  assert.ok(until >= originalDeadline);
  assert.equal((await read(zones.pizza.origin, bots[0], old)).status, 204);
  await unlink(marker);
  assert.equal((await read(zones.pizza.origin, bots[0], old)).status, 401);
  assert.notEqual(enroll().status, 0);
  await writeFile(marker, saved, { mode: 0o644 });
  const retriedEnrollment = enroll();
  assert.equal(retriedEnrollment.status, 0, retriedEnrollment.stderr);
  assert.equal(await readFile(marker, "utf8"), saved);
  assert.equal((await read(zones.pizza.origin, bots[0], old)).status, 204);
  const late = signed(`zone:${bots[0]}:pizza:${now + 60}:${until + 1}`);
  assert.equal((await read(zones.pizza.origin, bots[0], late)).status, 401);
  const exchange = signed(`exchange:${bots[0]}:pizza:${now + 30}:${originalDeadline}`);
  assert.equal((await refresh(zones.pizza.origin, exchange)).status, 401);
  const transfer = signed(`relocate2:${bots[0]}:pizza:5:${now + 30}:${originalDeadline}`);
  assert.equal((await refresh(zones.pizza.origin, transfer)).status, 200);
  const refreshed = await refresh(zones.pizza.origin, old);
  assert.equal(refreshed.status, 200);
  const upgraded = (await refreshed.json()).accessToken;
  assert.match(upgraded, /^zone2:8863203143:pizza:5:/);
  assert.equal(upgraded.split(":")[5].split(".")[0], String(originalDeadline));
  await writeFile(marker, `4 ${until}\n`);
  assert.equal((await read(zones.pizza.origin, bots[0], old)).status, 401);
  await writeFile(marker, saved);
  const denied = join(gate, bots[0] + ".denied");
  await writeFile(denied, "", { mode: 0o644 });
  assert.equal((await read(zones.pizza.origin, bots[0], old)).status, 401);
  assert.equal((await refresh(zones.pizza.origin, transfer)).status, 401);
  await unlink(denied);
  const older = signed(`zone:${bots[0]}:pizza:${now + 60}:${originalDeadline - 10}`);
  assert.equal((await read(zones.pizza.origin, bots[0], older)).status, 204);
  const cutoff = join(revocations, bots[0] + ".cutoff");
  const latest = (await readFile(cutoff, "utf8")).trim().split(" ")[1];
  await writeFile(cutoff, `${originalDeadline - 28805} ${latest}\n`);
  assert.equal((await read(zones.pizza.origin, bots[0], older)).status, 401);
  assert.equal((await read(zones.pizza.origin, bots[0], old)).status, 204);
  const revokedTransfer = signed(`relocate2:${bots[0]}:pizza:5:${now + 30}:${originalDeadline - 10}`);
  assert.equal((await refresh(zones.pizza.origin, revokedTransfer)).status, 401);
  return upgraded;
}

async function exercise(env, db, zones, epochFile, gate, revocations, enroll, old) {
  const first = await login(env, bots[0]), peer = await login(env, bots[1]);
  assert.equal(first.status, 200); assert.equal(peer.status, 200);
  const selected = (await first.json()).accessToken, legacy = (await peer.json()).accessToken;
  assert.match(selected, /^zone2:8863203143:pizza:5:/);
  assert.match(legacy, /^zone:8973044179:pasta:/);
  assert.equal((await read(zones.pizza.origin, bots[0], selected)).status, 204);
  assert.equal((await read(zones.pasta.origin, bots[1], legacy)).status, 204);
  assert.equal((await read(zones.pizza.origin, bots[1], selected)).status, 401);
  const upgraded = await checkTransition(zones, epochFile, gate, revocations, enroll, old);
  await writeFile(epochFile, "6\n");
  assert.equal((await read(zones.pizza.origin, bots[0], selected)).status, 401);
  assert.equal((await read(zones.pizza.origin, bots[0], old)).status, 401);
  assert.equal((await read(zones.pizza.origin, bots[0], upgraded)).status, 401);
  db.prepare("UPDATE runtime_ownership_candidate SET epoch=6,phase='fencing',target_zone='pasta',operation_id=? WHERE bot=?")
    .run("a".repeat(32), bots[0]);
  assert.equal((await login(env, bots[0])).status, 503);
  assert.equal((await read(zones.pasta.origin, bots[1], legacy)).status, 204);
  assert.equal((await login(env, bots[1])).status, 200);
}

if (process.getuid?.() !== 0 || process.env.GITHUB_ACTIONS !== "true" || !process.argv[2]) {
  throw new Error("requires an isolated root CI runner and agent artifact");
}
const root = await mkdtemp(join(tmpdir(), "t4-browser-epoch-"));
await chmod(root, 0o755);
const binary = join(root, "agent"), epochs = join(root, "epochs"), epochFile = join(epochs, bots[0] + ".epoch");
await copyFile(resolve(process.argv[2]), binary); await chmod(binary, 0o755);
await mkdir(epochs, { mode: 0o755 });
await writeFile(epochFile, "5\n", { mode: 0o644 });
const gate = join(root, "gate"), revocations = join(root, "revocations");
await mkdir(gate, { mode: 0o755 }); await mkdir(revocations, { mode: 0o700 });
await chown(revocations, 65534, 65534);
const transitionSeals = join(root, "transition-seals"), revocationSeals = join(root, "revocation-seals");
const control = join(root, "control");
await mkdir(transitionSeals, { mode: 0o700 }); await mkdir(revocationSeals, { mode: 0o700 });
await mkdir(control, { mode: 0o755 });
await writeFile(join(epochs, bots[0] + ".lock"), "", { mode: 0o600 });
await writeFile(join(revocationSeals, bots[0] + ".seal"), "t4-session-seal-v1\n", { mode: 0o600 });
for (const [name, content] of [[bots[0] + ".lock", ""], [bots[0] + ".cutoff", "0 0\n"]]) {
  const path = join(revocations, name);
  await writeFile(path, content, { mode: 0o600 }); await chown(path, 65534, 65534);
}
let db, first, second;
try {
  db = await database();
  await checkRelocationPrerequisites(binary, epochs, gate, revocations);
  first = await agent(binary, "pizza", undefined, gate, revocations);
  second = await agent(binary, "pasta");
  const zones = { pizza: first, pasta: second };
  globalThis.fetch = (url, options) => {
    const target = new URL(url), zone = target.hostname === "pizza.example" ? "pizza" :
      target.hostname === "pasta.example" ? "pasta" : null;
    if (target.protocol !== "https:" || !zone) throw new Error("unexpected network destination");
    return nativeFetch(zones[zone].origin + target.pathname + target.search, options);
  };
  const env = { ENFORCE_ACCESS_EPOCH: "0", ACCESS_EPOCH_BOTS: JSON.stringify([bots[0]]),
    ZONE_ROUTES: JSON.stringify(Object.fromEntries(Object.entries(keys).map(([zone, key]) =>
      [zone, { endpoint: `https://${zone}.example`, key }]))),
    ACCESS: { prepare: (sql) => ({ bind: (...args) => ({ first: async () => db.prepare(sql).get(...args) ?? null }) }) } };
  const enroll = () => spawnSync("/usr/bin/python3", ["scripts/provision-epoch-transition.py", bots[0],
    "--epoch-root", epochs, "--transition-seals", transitionSeals, "--revocation-root", revocations,
    "--revocation-seals", revocationSeals, "--gate-root", gate, "--control-root", control,
    "--agent-user", "nobody"], { encoding: "utf8" });
  const original = await login(env, bots[0]);
  assert.equal(original.status, 200);
  const old = (await original.json()).accessToken;
  assert.match(old, /^zone:8863203143:pizza:/);
  assert.equal((await read(zones.pizza.origin, bots[0], old)).status, 204);
  env.ENFORCE_ACCESS_EPOCH = "selective";
  const firstEnrollment = enroll();
  assert.equal(firstEnrollment.status, 0, firstEnrollment.stderr);
  await stop(first.child);
  first = await agent(binary, "pizza", epochs, gate, revocations);
  zones.pizza = first;
  await exercise(env, db, zones, epochFile, gate, revocations, enroll, old);
  console.log("selective central issuance, epoch invalidation and legacy peer isolation passed");
} finally {
  globalThis.fetch = nativeFetch;
  if (db) db.close();
  await stop(first?.child); await stop(second?.child);
  await rm(root, { recursive: true, force: true });
}
