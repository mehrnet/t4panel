import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { isAgentMessage } from "../dist/agent.js";

const fixtures = JSON.parse(readFileSync(new URL("../fixtures/agent-messages.json", import.meta.url)));
for (const { name, message, valid } of fixtures) {
  test(name, () => assert.equal(isAgentMessage(message), valid));
}
