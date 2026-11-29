import assert from "node:assert/strict";
import test from "node:test";
import { AccessStore } from "../dist/access-store.js";
import { OwnerAccess } from "../dist/owner-access.js";
import { ownerHandler } from "../dist/owner-http.js";
import { routes } from "../dist/workspace.js";

test("bot sign-in scopes sessions and rotation revokes prior credentials and sessions", async () => {
  const store = new AccessStore();
  const bot = "8863203143";
  const peer = "8973044179";
  const now = 1000;
  const access = new OwnerAccess({ async lookup() { return { zoneId: "offline", confirmedAt: now }; } },
    new Set([bot, peer]), () => now, store);
  const handler = ownerHandler(access, "0".repeat(64));
  const password = "a".repeat(64);
  const send = (path, init) => handler(new Request("https://panel.test" + path, init));
  const login = (username, secret) => send("/v1/bot-session", {
    method: "POST", headers: { Authorization: "Basic " + Buffer.from(username + ":" + secret).toString("base64") },
  });
  try {
    store.setBotPassword(bot, password);
    assert.equal((await login(peer, password)).status, 401);
    const response = await login(bot, password);
    assert.equal(response.status, 200);
    const cookie = response.headers.get("set-cookie").split(";")[0];
    const init = { headers: { cookie } };
    assert.deepEqual(await (await send("/v1/bot-session", init)).json(), { botId: bot });
    assert.equal((await send(routes.overview + "?botId=" + peer, init)).status, 404);
    assert.equal((await send(routes.overview + "?botId=" + bot, init)).status, 200);
    store.setBotPassword(bot, "b".repeat(64));
    assert.equal((await send("/v1/bot-session", init)).status, 401);
    assert.equal((await login(bot, password)).status, 401);
    assert.equal((await login(bot, "b".repeat(64))).status, 200);
    store.setBotPassword(bot, null);
    assert.equal((await login(bot, "b".repeat(64))).status, 401);
  } finally {
    store.close();
  }
});
