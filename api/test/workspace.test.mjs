import assert from "node:assert/strict";
import test from "node:test";
import { resolveWorkspace, routes } from "../dist/workspace.js";

const owner = { ownerId: "owner-a", grants: [{ botId: "bot-a", zoneId: "pizza" }] };

test("one ownership grant opens all workspace views", () => {
  for (const [view, path] of Object.entries(routes)) {
    const result = resolveWorkspace(owner, "bot-a", path);
    assert.equal(result.status, 200);
    assert.equal(result.view, view);
    assert.equal(result.zoneId, "pizza");
  }
});

test("anonymous and cross-bot access are rejected", () => {
  for (const path of Object.values(routes)) {
    assert.equal(resolveWorkspace(null, "bot-a", path).status, 401);
    assert.equal(resolveWorkspace(owner, "bot-b", path).status, 404);
  }
});
