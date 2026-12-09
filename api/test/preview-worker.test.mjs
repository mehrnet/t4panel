import assert from "node:assert/strict";
import test from "node:test";
import preview from "../dist/preview-worker.js";

test("preview login accepts only its explicit browser origin", async () => {
  const env = { ACCESS: { prepare: () => { throw new Error("unexpected database access"); } } };
  const request = (origin, method = "OPTIONS") => new Request("https://t4panel-api-preview.mehrnet.com/v1/bot-session", {
    method, headers: { Origin: origin },
  });
  const accepted = await preview.fetch(request("https://t4panel-preview.mehrnet.com"), env);
  assert.equal(accepted.status, 204);
  assert.equal(accepted.headers.get("Access-Control-Allow-Origin"), "https://t4panel-preview.mehrnet.com");
  assert.equal((await preview.fetch(request("https://t4panel.mehrnet.com"), env)).status, 403);
  assert.equal((await preview.fetch(request("https://example.net"), env)).status, 403);
  assert.equal((await preview.fetch(request("https://t4panel-preview.mehrnet.com", "POST"), env)).status, 401);
});
