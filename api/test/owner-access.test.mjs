import assert from "node:assert/strict";
import test from "node:test";
import { OwnerAccess } from "../dist/owner-access.js";

const request = (cookie) => new Request("https://t4panel.example/t4panel/filemanager", {
  headers: cookie ? { cookie: cookie.split(";")[0] } : {},
});

test("owner grants scope the picker and resolve fresh placement only for owned bots", async () => {
  let lookups = 0;
  const access = new OwnerAccess({ lookup: async () => {
    lookups++;
    return { zoneId: "fixture", confirmedAt: 0 };
  } }, new Set(["101", "102"]), () => 0);
  assert.throws(() => access.enrollVerifiedOwner("owner", "103"));
  access.enrollVerifiedOwner("owner", "101");
  const cookie = access.issueSession("owner");
  assert.match(cookie, /; Path=\/; Secure; HttpOnly; SameSite=Strict;/);
  assert.equal((await access.workspace(request(), "101")).status, 401);
  assert.equal((await access.workspace(request(cookie), "102")).status, 404);
  assert.deepEqual(access.botPicker(request(cookie)), { status: 200, botIds: ["101"] });
  assert.equal((await access.workspace(request(cookie), "101")).zoneId, "fixture");
  access.revokeGrant("owner", "101");
  assert.deepEqual(access.botPicker(request(cookie)), { status: 200, botIds: [] });
  assert.equal((await access.workspace(request(cookie), "101")).status, 404);
  assert.equal(lookups, 1);
});

test("expired sessions and stale or unavailable placement fail closed", async () => {
  let now = 0;
  let unavailable = false;
  const access = new OwnerAccess({ lookup: async () => {
    if (unavailable) throw new Error("offline");
    return { zoneId: "fixture", confirmedAt: 0 };
  } }, new Set(["101"]), () => now);
  access.enrollVerifiedOwner("owner", "101");
  const req = request(access.issueSession("owner"));
  now = 300_000;
  assert.equal((await access.workspace(req, "101")).status, 503);
  unavailable = true;
  assert.equal((await access.workspace(req, "101")).status, 503);
  now = 1_800_000;
  assert.equal(access.botPicker(req).status, 401);
  assert.equal((await access.workspace(req, "101")).status, 401);
});

test("revocation during placement lookup prevents access", async () => {
  let finish;
  const access = new OwnerAccess({ lookup: () => new Promise((done) => { finish = done; }) },
    new Set(["101"]), () => 0);
  access.enrollVerifiedOwner("owner", "101");
  const result = access.workspace(request(access.issueSession("owner")), "101");
  access.revokeGrant("owner", "101");
  finish({ zoneId: "fixture", confirmedAt: 0 });
  assert.equal((await result).status, 404);
});
