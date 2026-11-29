import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { AccessStore } from "../dist/access-store.js";
import { OwnerAccess } from "../dist/owner-access.js";
import { ownerHandler } from "../dist/owner-http.js";
import { placementInventory } from "../dist/placement-inventory.js";

const operator = "ab".repeat(32);
const grant = "/v1/operator/grant?owner=alice&botId=101";
const otherGrant = "/v1/operator/grant?owner=alice&botId=102";
const request = (route, method = "GET", token, cookie) =>
  new Request("https://t4panel.example" + route, {
    method,
    headers: { ...(token ? { Authorization: "Bearer " + token } : {}), ...(cookie ? { Cookie: cookie } : {}) },
  });

test("operator enrollment, single-use login, and revocation survive SQLite reopen", async () => {
  const dir = mkdtempSync(join(tmpdir(), "t4panel-"));
  const path = join(dir, "access.db");
  let store = new AccessStore(path);
  const inventory = { lookup: async () => ({ zoneId: "fixture", confirmedAt: 0 }) };
  const handler = () => ownerHandler(new OwnerAccess(inventory, new Set(["101", "102"]), () => 0, store), operator);
  try {
    let handle = handler();
    assert.equal((await handle(request(grant, "POST"))).status, 401);
    assert.equal((await handle(request(grant.replace("101", "103"), "POST", operator))).status, 400);
    const issued = await handle(request(grant, "POST", operator));
    assert.equal(issued.status, 201);
    assert.equal(issued.headers.get("cache-control"), "no-store");
    const { code } = await issued.json();
    const login = await handle(request("/v1/session", "POST", code));
    assert.equal(login.status, 200);
    const cookie = login.headers.get("set-cookie").split(";")[0];
    store.close();
    store = new AccessStore(path);
    handle = handler();
    assert.equal((await handle(request("/v1/session", "POST", code))).status, 401);
    const picker = await handle(request("/v1/bots", "GET", null, cookie));
    assert.deepEqual((await picker.json()).botIds, ["101"]);
    assert.equal((await handle(request("/t4panel/filemanager?botId=101", "GET", null, cookie))).status, 200);
    const another = await handle(request(otherGrant, "POST", operator));
    const outstanding = (await another.json()).code;
    await handle(request(otherGrant, "DELETE", operator));
    assert.equal((await handle(request("/v1/session", "POST", outstanding))).status, 401);
    await handle(request(grant, "DELETE", operator));
    assert.equal((await handle(request("/t4panel/filemanager?botId=101", "GET", null, cookie))).status, 404);
  } finally {
    store.close();
    rmSync(dir, { recursive: true });
  }
});

test("inventory requests one bot, blocks redirects, and rejects mismatched placement", async () => {
  const endpoint = new URL("https://inventory.example/placement");
  const inventory = placementInventory(endpoint, "scoped", async (url, options) => {
    assert.equal(url.searchParams.get("botId"), "101");
    assert.equal(options.headers.Authorization, "Bearer scoped");
    assert.equal(options.redirect, "error");
    assert.ok(options.signal instanceof AbortSignal);
    return Response.json({ botId: "102", zoneId: "fixture", confirmedAt: 0 });
  });
  assert.equal(await inventory.lookup("101"), null);
});
