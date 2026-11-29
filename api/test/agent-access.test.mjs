import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { agentAccess, signReadGrant } from "../dist/agent-access.js";

const fixture = JSON.parse(readFileSync(new URL("../../contracts/fixtures/read-grant.json", import.meta.url)));

test("TypeScript signs the shared Rust grant fixture", () => {
  const { botId, zoneId, view, key, now, token } = fixture;
  assert.equal(signReadGrant(botId, zoneId, view, key, now * 1000), token);
});

test("agent client routes to the confirmed zone and rejects non-success", async () => {
  const check = agentAccess(JSON.stringify({ pizza: { endpoint: "https://agent.example", key: fixture.key } }),
    async (url, options) => {
      assert.equal(url.href, "https://agent.example/v1/read-access/8863203143/files");
      assert.match(options.headers.Authorization, /^Bearer v1:8863203143:pizza:files:/);
      assert.equal(options.redirect, "error");
      return new Response(null, { status: 401 });
    });
  assert.equal(await check(fixture.botId, "pizza", "files"), false);
  assert.equal(await check(fixture.botId, "pasta", "files"), false);
});

test("file route proxy forwards only owned bot requests and denies traversal", async () => {
  const { agentFiles } = await import("../dist/agent-access.js");
  const { OwnerAccess } = await import("../dist/owner-access.js");
  const { ownerHandler } = await import("../dist/owner-http.js");
  let calls = 0;
  const files = agentFiles(JSON.stringify({ pizza: { endpoint: "https://agent.example", key: fixture.key } }),
    async (url, options) => {
      calls++;
      assert.equal(url.pathname, "/v1/files/8863203143/index.php");
      assert.match(options.headers.Authorization, /^Bearer v1:8863203143:pizza:files:/);
      return Response.json({ path: "index.php", origin: "shared", text: "fixture" });
    });
  const access = new OwnerAccess({ lookup: async () => ({ zoneId: "pizza", confirmedAt: 0 }) },
    new Set([fixture.botId]), () => 0);
  access.enrollVerifiedOwner("owner", fixture.botId);
  const cookie = access.issueSession("owner").split(";")[0];
  const handle = ownerHandler(access, fixture.key, files);
  const read = (bot, path) => handle(new Request(
    `https://panel.example/t4panel/filemanager?botId=${bot}&path=${encodeURIComponent(path)}`,
    { headers: { Cookie: cookie } },
  ));
  assert.equal((await read("8973044179", "index.php")).status, 404);
  assert.equal((await read(fixture.botId, "../index.php")).status, 404);
  assert.equal((await (await read(fixture.botId, "index.php")).json()).text, "fixture");
  assert.equal(calls, 1);
});

test("database proxy signs scoped reads, validates queries, and rechecks placement", async () => {
  const { agentDatabase } = await import("../dist/agent-access.js");
  const { OwnerAccess } = await import("../dist/owner-access.js");
  const { ownerHandler } = await import("../dist/owner-http.js");
  let zoneId = "pizza";
  let move = false;
  let calls = 0;
  const database = agentDatabase(JSON.stringify({ pizza: { endpoint: "https://agent.example", key: fixture.key } }),
    async (url, options) => {
      calls++;
      assert.equal(url.pathname, "/v1/database/8863203143");
      assert.equal(url.search, "?table=items&limit=1&offset=0");
      assert.match(options.headers.Authorization, /^Bearer v1:8863203143:pizza:database:/);
      if (move) zoneId = "pasta";
      return Response.json({ columns: ["id"], rows: [["1"]], nextOffset: null });
    });
  const access = new OwnerAccess({ lookup: async () => ({ zoneId, confirmedAt: 0 }) },
    new Set([fixture.botId]), () => 0);
  access.enrollVerifiedOwner("owner", fixture.botId);
  const cookie = access.issueSession("owner").split(";")[0];
  const handle = ownerHandler(access, fixture.key, undefined, undefined, database);
  const read = (bot, query) => handle(new Request(
    `https://panel.example/t4panel/database?botId=${bot}&${query}`, { headers: { Cookie: cookie } },
  ));
  const query = "table=items&limit=1&offset=0";
  assert.equal((await read("8973044179", query)).status, 404);
  for (const invalid of ["table=a.b", "limit=26", "offset=10001", "limit=1&limit=2", "sql=select"]) {
    assert.equal((await read(fixture.botId, invalid)).status, 400);
  }
  assert.deepEqual((await (await read(fixture.botId, query)).json()).rows, [["1"]]);
  move = true;
  assert.equal((await read(fixture.botId, query)).status, 503);
  assert.equal(calls, 2);
});

test("owner audit correlates agent reads without logging credentials or data", async (t) => {
  const log = t.mock.method(console, "info", () => {});
  const { agentFiles } = await import("../dist/agent-access.js");
  const { OwnerAccess } = await import("../dist/owner-access.js");
  const { ownerHandler } = await import("../dist/owner-http.js");
  const access = new OwnerAccess({ lookup: async () => ({ zoneId: "pizza", confirmedAt: 0 }) },
    new Set([fixture.botId]), () => 0);
  access.enrollVerifiedOwner("fixture_owner", fixture.botId);
  const cookie = access.issueSession("fixture_owner").split(";")[0];
  let forwarded;
  const client = agentFiles(JSON.stringify({ pizza: { endpoint: "https://agent.example", key: fixture.key } }),
    async (_url, options) => {
      forwarded = options.headers["X-Request-ID"];
      return Response.json({ text: "PRIVATE_FILE_PAYLOAD" });
    });
  const handle = ownerHandler(access, fixture.key, client);
  const response = await handle(new Request(
    `https://panel.example/t4panel/filemanager?botId=${fixture.botId}&path=private.php`,
    { headers: { Cookie: cookie, "X-Request-ID": "untrusted" } },
  ));
  assert.equal(response.status, 200);
  assert.equal(response.headers.get("X-Request-ID"), forwarded);
  assert.match(forwarded, /^[0-9a-f-]{36}$/);
  const serialized = log.mock.calls[0].arguments[0];
  const event = JSON.parse(serialized);
  assert.equal(event.requestId, forwarded);
  assert.equal(event.actor, "fixture_owner");
  assert.equal(event.bot, fixture.botId);
  assert.equal(event.operation, "files");
  assert.equal(event.status, 200);
  for (const secret of [cookie, fixture.key, "PRIVATE_FILE_PAYLOAD", "private.php", "untrusted"]) {
    assert.equal(serialized.includes(secret), false);
  }
});
