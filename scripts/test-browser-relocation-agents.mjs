/** Exercise session relocation with two fenced disposable zone agents. */
import assert from "node:assert/strict";
import { createHash, createHmac } from "node:crypto";
import { spawn } from "node:child_process";
import { chmod, chown, copyFile, mkdir, mkdtemp, readFile, rename, rm, unlink, writeFile } from "node:fs/promises";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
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

async function makeZone(root, name, epochs) {
  const base = join(root, name), gate = join(base, "gate"), revocations = join(base, "revocations");
  await mkdir(base, { mode: 0o755 }); await mkdir(gate, { mode: 0o755 });
  await mkdir(revocations, { mode: 0o700 }); await chown(revocations, 65534, 65534);
  for (const [bot, epoch] of Object.entries(epochs)) {
    await writeFile(join(base, bot + ".epoch"), `${epoch}\n`, { mode: 0o644 });
    for (const [suffix, content] of [[".lock", ""], [".cutoff", "0 0\n"]]) {
      const path = join(revocations, bot + suffix);
      await writeFile(path, content, { mode: 0o600 }); await chown(path, 65534, 65534);
    }
  }
  return { base, gate, revocations };
}

async function start(binary, name, roots) {
  const address = `127.0.0.1:${await port()}`;
  const env = Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.startsWith("T4PANEL_AGENT_")));
  Object.assign(env, { T4PANEL_AGENT_LISTEN: address, T4PANEL_AGENT_TOKEN: token,
    T4PANEL_AGENT_ZONE: name, T4PANEL_AGENT_GRANT_KEY: keys[name], T4PANEL_AGENT_ACCESS_EPOCH_ROOT: roots.base,
    T4PANEL_AGENT_ACCESS_GATE_ROOT: roots.gate, T4PANEL_AGENT_REVOCATION_ROOT: roots.revocations });
  const child = spawn(binary, ["serve"], { env, uid: 65534, gid: 65534, stdio: ["ignore", "ignore", "pipe"] });
  let errors = "";
  child.stderr.on("data", (part) => { errors = (errors + part.toString()).slice(-4000); });
  const origin = `http://${address}`;
  for (let attempt = 0; attempt < 100; attempt++) {
    if (child.exitCode !== null || child.signalCode !== null) throw new Error("agent exited: " + errors);
    try {
      if ((await nativeFetch(origin + "/v1/capabilities", { headers: { Authorization: "Bearer " + token },
        signal: AbortSignal.timeout(500) })).status === 200) return { child, origin, ...roots };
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
  for (const name of ["0001_browser_access.sql", "0002_zone_inventory.sql", "0003_bot_username.sql",
    "0004_runtime_ownership_candidate.sql", "0005_runtime_ownership_guard.sql", "0006_runtime_ownership_source.sql"]) {
    db.exec(await readFile(new URL("../api/migrations/" + name, import.meta.url), "utf8"));
  }
  for (const bot of bots) {
    db.prepare("INSERT INTO bot_credentials(bot,digest) VALUES(?,?)")
      .run(bot, createHash("sha256").update(password).digest("hex"));
    db.prepare("INSERT INTO bot_placements(bot,zone,status) VALUES(?,'pizza','live')").run(bot);
    db.prepare("INSERT INTO runtime_ownership_candidate(bot,owner_zone,epoch,phase) VALUES(?,'pizza',5,'active')").run(bot);
  }
  return db;
}

function send(env, path, authorization) {
  return worker.fetch(new Request("https://t4panel-api.mehrnet.com" + path, {
    method: "POST", headers: { Origin: "https://t4panel.mehrnet.com", Authorization: authorization },
  }), env);
}
function login(env, bot) {
  return send(env, "/v1/bot-session", "Basic " + Buffer.from(bot + ":" + password).toString("base64"));
}
function relocate(env, accessToken) { return send(env, "/v1/session/relocate", "Bearer " + accessToken); }
function read(origin, bot, accessToken) {
  return nativeFetch(`${origin}/v1/read-access/${bot}/files`, {
    headers: { Authorization: "Bearer " + accessToken }, signal: AbortSignal.timeout(5000),
  });
}
function signed(claims) {
  return claims + "." + createHmac("sha256", Buffer.from(keys.pizza, "hex")).update(claims).digest("hex");
}

async function fence(db, source, target, original) {
  const deadline = Number(original.split(":")[5].split(".")[0]), issue = deadline - 28800;
  const sourceCutoff = join(source.revocations, bots[0] + ".cutoff");
  const latest = (await readFile(sourceCutoff, "utf8")).trim().split(" ")[1];
  await writeFile(join(source.gate, bots[0] + ".denied"), "", { mode: 0o644 });
  await writeFile(join(target.gate, bots[0] + ".denied"), "", { mode: 0o644 });
  await writeFile(join(source.base, bots[0] + ".epoch"), "6\n");
  await writeFile(sourceCutoff, `${issue - 5} ${latest}\n`);
  await writeFile(join(target.revocations, bots[0] + ".cutoff"), await readFile(sourceCutoff));
  db.prepare("UPDATE bot_placements SET zone='pasta',status='live' WHERE bot=?").run(bots[0]);
  db.prepare(`UPDATE runtime_ownership_candidate SET owner_zone='pasta',epoch=7,
    last_source_zone='pizza',last_operation_id=? WHERE bot=?`).run("e".repeat(32), bots[0]);
  return deadline;
}

async function exercise(env, db, zones) {
  const first = await login(env, bots[0]), peer = await login(env, bots[1]);
  assert.equal(first.status, 200); assert.equal(peer.status, 200);
  const original = (await first.json()).accessToken, peerToken = (await peer.json()).accessToken;
  const deadline = await fence(db, zones.pizza, zones.pasta, original);
  assert.equal((await read(zones.pizza.origin, bots[0], original)).status, 401);
  assert.equal((await read(zones.pizza.origin, bots[1], peerToken)).status, 204);
  assert.equal((await relocate(env, original)).status, 503);
  await unlink(join(zones.pasta.gate, bots[0] + ".denied"));
  const cutoff = join(zones.pasta.revocations, bots[0] + ".cutoff"), hidden = cutoff + ".hidden";
  await rename(cutoff, hidden);
  try { assert.equal((await relocate(env, original)).status, 503); }
  finally { await rename(hidden, cutoff); }
  const result = await relocate(env, original);
  assert.equal(result.status, 200);
  const moved = await result.json();
  assert.equal(moved.zoneId, "pasta"); assert.equal(moved.zoneEndpoint, "https://pasta.example");
  assert.equal(Number(moved.accessToken.split(":")[5].split(".")[0]), deadline);
  assert.equal((await read(zones.pasta.origin, bots[0], moved.accessToken)).status, 204);
  assert.equal((await read(zones.pasta.origin, bots[1], moved.accessToken)).status, 401);
  const now = Math.floor(Date.now() / 1000);
  const revoked = signed(`zone2:${bots[0]}:pizza:5:${now + 60}:${deadline - 10}`);
  assert.equal((await relocate(env, revoked)).status, 503);
  db.prepare("UPDATE runtime_ownership_candidate SET epoch=9 WHERE bot=?").run(bots[0]);
  assert.equal((await relocate(env, original)).status, 503);
  assert.equal((await read(zones.pizza.origin, bots[1], peerToken)).status, 204);
}

if (process.getuid?.() !== 0 || process.env.GITHUB_ACTIONS !== "true" || !process.argv[2]) {
  throw new Error("requires an isolated root CI runner and agent artifact");
}
const root = await mkdtemp(join(tmpdir(), "t4-browser-relocation-"));
await chmod(root, 0o755);
const binary = join(root, "agent");
await copyFile(resolve(process.argv[2]), binary); await chmod(binary, 0o755);
let db, first, second;
try {
  db = await database();
  first = await start(binary, "pizza", await makeZone(root, "pizza", { [bots[0]]: 5, [bots[1]]: 5 }));
  second = await start(binary, "pasta", await makeZone(root, "pasta", { [bots[0]]: 7 }));
  const zones = { pizza: first, pasta: second };
  globalThis.fetch = (url, options) => {
    const target = new URL(url), zone = target.hostname === "pizza.example" ? "pizza" :
      target.hostname === "pasta.example" ? "pasta" : null;
    if (target.protocol !== "https:" || !zone) throw new Error("unexpected network destination");
    return nativeFetch(zones[zone].origin + target.pathname + target.search, options);
  };
  const env = { ENABLE_SESSION_RELOCATION: "1", ENFORCE_ACCESS_EPOCH: "1",
    ZONE_ROUTES: JSON.stringify(Object.fromEntries(Object.entries(keys).map(([zone, key]) =>
      [zone, { endpoint: `https://${zone}.example`, key }]))),
    ACCESS: { prepare: (sql) => ({ bind: (...args) => ({ first: async () => db.prepare(sql).get(...args) ?? null }) }) } };
  await exercise(env, db, zones);
  console.log("cross-zone session relocation retained deadlines, revocations, fencing and peer access");
} finally {
  globalThis.fetch = nativeFetch;
  if (db) db.close();
  await stop(first?.child); await stop(second?.child);
  await rm(root, { recursive: true, force: true });
}
