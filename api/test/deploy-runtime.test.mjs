import assert from "node:assert/strict";
import test from "node:test";
import { deployRuntime } from "../dist/deploy-runtime.js";

test("runtime switch requires review of the exact candidate before accessing deployment paths", async () => {
  const expectedRevision = "a".repeat(40);
  const expectedPublished = "b".repeat(40);
  const options = { expectedRevision, expectedPublished };
  for (const operatorReviewedRevision of [undefined, expectedPublished, true]) {
    await assert.rejects(
      deployRuntime({ ...options, operatorReviewedRevision }, null),
      /requires operator review of the exact revision/,
    );
  }
  await assert.rejects(
    deployRuntime({ expectedPublished }, null),
    /requires operator review of the exact revision/,
  );
});
