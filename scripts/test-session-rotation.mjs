/** Check central password changes against a real, disposable zone agent. */
import assert from "node:assert/strict";
import { createHash, createHmac } from "node:crypto";
import { spawn } from "node:child_process";
import { createServer } from "node:net";
import { DatabaseSync } from "node:sqlite";
import { setTimeout as delay } from "node:timers/promises";
import worker from "../api/dist/browser-worker.js";

const bots = ["7654321098", "7654321099"];
const passwords = ["a".repeat(64), "b".repeat(64), "c".repeat(64)];
const key = "d".repeat(64), nativeFetch = globalThis.fetch;
const digest = (value) => createHash("sha256").update(value).digest("hex");

async function unusedPort() {
  const server = createServer();
  await new Promise((ok, fail) => server.once("error", fail).listen(0, "127.0.0.1", ok));
  const port = server.address().port;
  await new Promise((ok, fail) => server.close((error) => error ? fail(error) : ok()));
  return port;
}

function fixtureDatabase() {
  const db = new DatabaseSync(":memory:");
  db.exec("CREATE TABLE bot_credentials(bot TEXT PRIMARY KEY, digest TEXT NOT NULL);" +
    "CREATE TABLE bot_placements(bot TEXT PRIMARY KEY, zone TEXT NOT NULL, username TEXT)");
  const credential = db.prepare("INSERT INTO bot_credentials(bot,digest) VALUES(?,?)");
  const placement = db.prepare("INSERT INTO bot_placements(bot,zone) VALUES(?,?)");
  for (const [index, bot] of bots.entries()) {
    credential.run(bot, digest(passwords[index]));
    placement.run(bot, "pizza");
  }
  const access = { prepare: (sql) => ({ bind: (...args) => ({
    first: async () => db.prepare(sql).get(...args) ?? null,
  }) }) };
  return { db, access };
}

async function startAgent(binary, port) {
  const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !name.startsWith("T4PANEL_AGENT_")));
  Object.assign(env, { T4PANEL_AGENT_LISTEN: `127.0.0.1:${port}`, T4PANEL_AGENT_TOKEN: "e".repeat(64),
    T4PANEL_AGENT_ZONE: "pizza", T4PANEL_AGENT_GRANT_KEY: key });
  const child = spawn(binary, ["serve"], { env, stdio: ["ignore", "ignore", "pipe"] });
  let errors = "";
  child.stderr.on("data", (part) => { errors = (errors + part.toString()).slice(-4000); });
  const origin = `http://127.0.0.1:${port}`;
  for (let attempt = 0; attempt < 100; attempt++) {
    if (child.exitCode !== null) throw new Error("disposable agent exited: " + errors);
    try {
      await nativeFetch(origin + "/v1/read-access/7654321098/files", { signal: AbortSignal.timeout(500) });
      return { child, origin };
    } catch { await delay(50); }
  }
  child.kill("SIGKILL");
  throw new Error("disposable agent did not start");
}

function login(env, bot, password) {
  return worker.fetch(new Request("https://t4panel-api.mehrnet.com/v1/bot-session", {
    method: "POST", headers: { Origin: "https://t4panel.mehrnet.com",
      Authorization: "Basic " + Buffer.from(bot + ":" + password).toString("base64") },
  }), env);
}

function zone(origin, path, token, method = "GET") {
  return nativeFetch(origin + path, { method, headers: { Authorization: "Bearer " + token },
    signal: AbortSignal.timeout(5000) });
}

function token(claims) {
  return claims + "." + createHmac("sha256", Buffer.from(key, "hex")).update(claims).digest("hex");
}

async function deadlineChecks(origin) {
  const now = Math.floor(Date.now() / 1000), deadline = now + 10;
  const short = token(`zone:${bots[0]}:pizza:${now + 8}:${deadline}`);
  const response = await zone(origin, "/v1/session/refresh", short, "POST");
  assert.equal(response.status, 200);
  const renewed = await response.json();
  assert.equal(renewed.expiresAt, deadline * 1000);
  await delay(Math.max(0, (deadline + 1) * 1000 - Date.now()));
  assert.equal((await zone(origin, `/v1/read-access/${bots[0]}/files`, renewed.accessToken)).status, 401);
  assert.equal((await zone(origin, "/v1/session/refresh", renewed.accessToken, "POST")).status, 401);
}

async function exercise(env, db, origin) {
  const first = await login(env, bots[0], passwords[0]);
  const peer = await login(env, bots[1], passwords[1]);
  assert.equal(first.status, 200); assert.equal(peer.status, 200);
  const original = (await first.json()).accessToken, peerToken = (await peer.json()).accessToken;
  const claims = original.split(".")[0].split(":"), now = Math.floor(Date.now() / 1000);
  assert.deepEqual(claims.slice(0, 3), ["zone", bots[0], "pizza"]);
  assert.ok(Number(claims[3]) > now && Number(claims[3]) <= now + 3600);
  assert.ok(Number(claims[4]) > now && Number(claims[4]) <= now + 8 * 3600);
  assert.equal((await zone(origin, `/v1/read-access/${bots[0]}/files`, original)).status, 204);
  assert.equal((await zone(origin, `/v1/read-access/${bots[1]}/files`, original)).status, 401);
  db.prepare("UPDATE bot_credentials SET digest=? WHERE bot=?").run(digest(passwords[2]), bots[0]);
  assert.equal((await login(env, bots[0], passwords[0])).status, 401);
  const rotated = await login(env, bots[0], passwords[2]);
  assert.equal(rotated.status, 200);
  assert.equal((await zone(origin, `/v1/read-access/${bots[0]}/files`, original)).status, 204);
  const refreshed = await zone(origin, "/v1/session/refresh", original, "POST");
  assert.equal(refreshed.status, 200);
  assert.equal((await refreshed.json()).accessToken.split(":")[4].split(".")[0], original.split(":")[4].split(".")[0]);
  db.prepare("DELETE FROM bot_credentials WHERE bot=?").run(bots[0]);
  assert.equal((await login(env, bots[0], passwords[2])).status, 401);
  assert.equal((await zone(origin, `/v1/read-access/${bots[0]}/files`, original)).status, 204);
  assert.equal((await zone(origin, `/v1/read-access/${bots[1]}/files`, peerToken)).status, 204);
  assert.equal((await login(env, bots[1], passwords[1])).status, 200);
  await deadlineChecks(origin);
}

const binary = process.argv[2];
if (!binary) throw new Error("usage: node scripts/test-session-rotation.mjs AGENT_BINARY");
const { db, access } = fixtureDatabase();
const { child, origin } = await startAgent(binary, await unusedPort());
try {
  globalThis.fetch = (url, options) => {
    const target = new URL(url);
    if (target.origin !== "https://zone.example") throw new Error("unexpected network destination");
    return nativeFetch(origin + target.pathname + target.search, options);
  };
  const env = { ACCESS: access, ZONE_ROUTES: JSON.stringify({
    pizza: { endpoint: "https://zone.example", key },
  }) };
  await exercise(env, db, origin);
  console.log("password rotation, revocation, zone refresh deadline and peer isolation passed");
} finally {
  globalThis.fetch = nativeFetch;
  db.close();
  if (child.exitCode === null) {
    child.kill("SIGTERM");
    await Promise.race([new Promise((resolve) => child.once("exit", resolve)), delay(3000)]);
    if (child.exitCode === null) child.kill("SIGKILL");
  }
}
