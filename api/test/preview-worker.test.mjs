import assert from "node:assert/strict";
import test from "node:test";
import worker from "../dist/preview-worker.js";

const origin = "https://t4panel-preview.mehrnet.com";
const bot = "8863203143";
const auth = (id) => "Basic " + Buffer.from(id + ":" + "a".repeat(64)).toString("base64");
const request = (authorization, method = "POST", requestOrigin = origin) => new Request(
  "https://t4panel-api-preview.mehrnet.com/v1/bot-session",
  { method, headers: { Origin: requestOrigin, ...(authorization ? { Authorization: authorization } : {}) } },
);

test("preview uses only its configured bot and fails closed before touching the database", async () => {
  const ACCESS = { prepare: () => { throw new Error("unexpected database access"); } };
  const env = { ACCESS, PREVIEW_BOT_ID: bot };
  assert.equal((await worker.fetch(request(auth("8973044179")), env)).status, 401);
  assert.equal((await worker.fetch(request("Basic !!!"), env)).status, 401);
  assert.equal((await worker.fetch(request(auth(bot)), { ACCESS })).status, 503);
  assert.equal((await worker.fetch(request(auth(bot), "POST", "https://other.example"), env)).status, 403);
  assert.equal((await worker.fetch(request(auth(bot), "POST", "https://t4panel.mehrnet.com"), env)).status, 403);
  const preflight = await worker.fetch(request(undefined, "OPTIONS"), env);
  assert.equal(preflight.status, 204);
  assert.equal(preflight.headers.get("Access-Control-Allow-Origin"), origin);
});

test("preview forwards the allowed bot to the normal login and preserves its CORS origin", async (t) => {
  const key = "b".repeat(64);
  const env = { PREVIEW_BOT_ID: bot,
    ACCESS: { prepare: () => ({ bind: (id) => ({ first: async () => id === bot ? { zone: "pizza-next" } : null }) }) },
    EXTRA_ZONE_ROUTES: JSON.stringify({ "pizza-next": { endpoint: "https://zone.example", key } }),
  };
  t.mock.method(globalThis, "fetch", async () =>
    Response.json({ accessToken: "fixture", expiresAt: Date.now() + 30000 }));
  const response = await worker.fetch(request(auth(bot)), env);
  assert.equal(response.status, 200);
  assert.equal(response.headers.get("Access-Control-Allow-Origin"), origin);
  assert.equal((await response.json()).zoneId, "pizza-next");
});
