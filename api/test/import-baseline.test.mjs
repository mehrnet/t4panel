import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { importBaseline } from "../dist/import-baseline.js";

test("baseline retains reviewed effective content and provenance without importing runtime data", async () => {
  const root = await mkdtemp(join(tmpdir(), "t4panel-git-"));
  try {
    const deploy = {
      bot_id: "101", package_key: "fixture", version: "1",
      release_dir: join(root, "releases/fixture/1/current"), instance_dir: join(root, "tenants/101"),
    };
    const output = join(root, "repos");
    for (const folder of [deploy.release_dir, deploy.instance_dir, output]) await mkdir(folder, { recursive: true });
    await writeFile(join(deploy.release_dir, "index.php"), "shared");
    await writeFile(join(deploy.instance_dir, "index.php"), "override");
    await writeFile(join(deploy.instance_dir, "config.php"), "credential");
    const file = { path: "index.php", origin: "private", sha256: createHash("sha256").update("override").digest("hex") };
    const review = { files: [file], deleted: ["old.php"] };
    await assert.rejects(importBaseline(output, root, "101", deploy, { ...review, deleted: ["index.php"] }));
    const revision = await importBaseline(output, root, "101", deploy, review);
    await assert.rejects(importBaseline(output, root, "101", deploy, review));
    const git = (...args) => execFileSync("git", ["-C", join(output, "101"), ...args], { encoding: "utf8" }).trim();
    assert.equal(git("rev-parse", "refs/t4panel/baseline"), revision);
    assert.equal(git("show", revision + ":index.php"), "override");
    assert.equal(git("ls-tree", "--name-only", revision), "index.php");
    const provenance = JSON.parse(git("show", "-s", "--format=%b", revision));
    assert.deepEqual(provenance, {package_key: "fixture", version: "1", ...review});
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("draft changes compare revisions and discard restores the baseline tree", async () => {
  const { gitDraft, DraftConflict } = await import("../dist/git-draft.js");
  const root = await mkdtemp(join(tmpdir(), "t4panel-draft-test-"));
  try {
    const deploy = {
      bot_id: "101", package_key: "fixture", version: "1",
      release_dir: join(root, "releases/fixture/1/current"), instance_dir: join(root, "tenants/101"),
    };
    const output = join(root, "repos");
    for (const folder of [deploy.release_dir, deploy.instance_dir, output]) await mkdir(folder, { recursive: true });
    await writeFile(join(deploy.release_dir, "index.php"), "baseline\n");
    const base = await importBaseline(output, root, "101", deploy, {
      files: [{ path: "index.php", origin: "shared", sha256: createHash("sha256").update("baseline\n").digest("hex") }],
      deleted: [],
    });
    const { releaseManifest } = await import("../dist/release-manifest.js");
    assert.equal(releaseManifest(output, "101", base).files[0].origin, "shared");
    assert.throws(() => releaseManifest(output, "101", "HEAD"));
    const first = gitDraft(output, "101");
    const second = gitDraft(output, "101");
    assert.equal(first.revision(), base);
    let head = first.apply(base, { kind: "create", path: "extra.php", text: "created\n" }, "owner_a");
    assert.throws(() => second.apply(base, { kind: "delete", path: "index.php" }, "owner_b"), DraftConflict);
    assert.throws(() => first.apply(head, { kind: "create", path: "../unsafe.php", text: "" }, "owner_a"));
    head = first.apply(head, { kind: "edit", path: "extra.php", text: "edited\n" }, "owner_a");
    head = first.apply(head, { kind: "rename", path: "extra.php", to: "src/extra.php" }, "owner_a");
    head = first.apply(head, { kind: "delete", path: "index.php" }, "owner_a");
    const manifest = releaseManifest(output, "101", head);
    assert.deepEqual(manifest.deleted, ["index.php"]);
    assert.deepEqual(manifest.files.map(({ path, origin }) => [path, origin]), [["src/extra.php", "private"]]);
    assert.match(first.diff(), /\+edited/);
    assert.match(first.diff(), /-baseline/);
    const discarded = first.apply(head, { kind: "discard" }, "owner_a");
    assert.notEqual(discarded, base);
    const { materializeRelease } = await import("../dist/materialize-release.js");
    const roots = { repositories: output, output: join(root, "staged"), shared: join(root, "shared") };
    await mkdir(roots.shared);
    const digest = releaseManifest(output, "101", base).files[0].sha256;
    const artifact = join(roots.shared, digest);
    await writeFile(artifact, "corrupt");
    await assert.rejects(materializeRelease(roots, "101", base), /differs from reviewed content/);
    await assert.rejects(readFile(join(roots.output, "101", "releases", base, "manifest.json")));
    await writeFile(artifact, "baseline\n");
    const baselineStage = await materializeRelease(roots, "101", base);
    const draftStage = await materializeRelease(roots, "101", head);
    assert.equal(baselineStage.runtime, draftStage.runtime);
    assert.equal(draftStage.runtime, join(roots.output, "101", "runtime"));
    assert.equal(await readFile(join(baselineStage.release, "source", "index.php"), "utf8"), "baseline\n");
    assert.equal(await readFile(join(draftStage.release, "source", "src", "extra.php"), "utf8"), "edited\n");
    await assert.rejects(readFile(join(draftStage.release, "source", "index.php")));
    await assert.rejects(materializeRelease(roots, "101", head));
    assert.deepEqual(releaseManifest(output, "101", head), manifest);
    assert.equal(releaseManifest(output, "101", discarded).files[0].origin, "shared");
    const { activateRelease } = await import("../dist/activate-release.js");
    const activate = (revision, expectedActive, entrypoints) => activateRelease({
      output: roots.output, repositories: output, bot: "101", revision, expectedActive, entrypoints,
    });
    assert.deepEqual(await activate(base, null, ["index.php"]), { active: base, previous: null });
    await assert.rejects(activate(head, base, ["index.php"]), /entrypoint missing/);
    assert.deepEqual(await activate(head, base, ["src/extra.php"]), { active: head, previous: base });
    const invalid = first.apply(discarded, { kind: "edit", path: "index.php", text: "<?php function broken( {" }, "owner_a");
    await materializeRelease(roots, "101", invalid);
    await assert.rejects(activate(invalid, head, ["index.php"]), /PHP lint failed/);
    assert.deepEqual(JSON.parse(await readFile(join(roots.output, "101", "activation.json"), "utf8")),
      { active: head, previous: base });
    await assert.rejects(activate(base, null, ["index.php"]), /Active revision changed/);
    assert.deepEqual(await activate(base, head, ["index.php"]), { active: base, previous: head });
    const { runtimeConfig } = await import("../dist/runtime-config.js");
    const config = (entry) => runtimeConfig({
      output: roots.output, repositories: output, bot: "101", deploymentId: "fixture",
      webEntrypoint: entry, jobs: [{ id: "check", entrypoint: entry, socket: "/tmp/fixture.sock", everySeconds: 1 }],
    });
    const rolledBack = await config("index.php");
    assert.equal(rolledBack.web.SCRIPT_FILENAME, join(baselineStage.release, "source", "index.php"));
    assert.equal(rolledBack.jobs[0].script_filename, rolledBack.web.SCRIPT_FILENAME);
    await assert.rejects(config("../index.php"), /outside release manifest/);
    await activate(head, base, ["src/extra.php"]);
    const selected = await config("src/extra.php");
    assert.equal(selected.jobs[0].script_filename, join(draftStage.release, "source", "src", "extra.php"));
    assert.equal(selected.runtime, rolledBack.runtime);
    assert.equal(selected.jobs[0].release_revision, head);
    assert.equal(rolledBack.jobs[0].release_revision, base);
    const { publishRuntime } = await import("../dist/publish-runtime.js");
    const publication = (revision, entry, validate) => publishRuntime({
      output: roots.output, repositories: output, bot: "101", deploymentId: "fixture",
      expectedRevision: revision, webEntrypoint: entry,
      jobs: [{ id: "check", entrypoint: entry, socket: "/tmp/fixture.sock", everySeconds: 1 }],
    }, validate);
    const validate = async (path) => {
      const pending = JSON.parse(await readFile(path, "utf8"));
      assert.equal(pending.web.SCRIPT_FILENAME, pending.jobs[0].script_filename);
      assert.match(pending.state_dir, /scheduler\/state$/);
    };
    await assert.rejects(publication(base, "src/extra.php", validate), /Active revision changed/);
    const published = await publication(head, "src/extra.php", validate);
    const candidate = await readFile(published, "utf8");
    await activate(base, head, ["index.php"]);
    await assert.rejects(publication(base, "index.php", async () => {
      await assert.rejects(activate(head, base, ["src/extra.php"]), { code: "EEXIST" });
      throw new Error("interrupted before publication");
    }), /interrupted before publication/);
    assert.equal(await readFile(published, "utf8"), candidate);
    const abandoned = join(roots.output, "101", ".activation-lock");
    await mkdir(abandoned);
    await writeFile(join(abandoned, "runtime.json"), "partial");
    await assert.rejects(publication(base, "index.php", validate), { code: "EEXIST" });
    assert.equal(await readFile(published, "utf8"), candidate);
    await rm(abandoned, { recursive: true });
    assert.equal(await publication(base, "index.php", validate), published);
    assert.equal(JSON.parse(await readFile(published, "utf8")).revision, base);
    const restored = first.apply(invalid, { kind: "discard" }, "owner_a");
    assert.equal(first.diff(), "");
    const git = (...args) => execFileSync("git", ["-C", join(output, "101"), ...args], { encoding: "utf8" });
    assert.match(git("show", "-s", "--format=%b", discarded), /Actor: owner_a/);
    assert.equal(git("show", "HEAD:index.php"), "baseline\n");
    assert.throws(() => second.apply(base, { kind: "delete", path: "index.php" }, "owner_b"), DraftConflict);
    const { draftHandler } = await import("../dist/draft-http.js");
    const { OwnerAccess } = await import("../dist/owner-access.js");
    const access = new OwnerAccess({ lookup: async () => ({ zoneId: "fixture", confirmedAt: 0 }) },
      new Set(["101", "102"]), () => 0);
    access.enrollVerifiedOwner("owner_a", "101");
    const cookie = access.issueSession("owner_a").split(";")[0];
    const handler = draftHandler(access, output, "https://panel.example");
    const post = (bot, origin, expected) => handler(new Request("https://panel.example/v1/draft?botId=" + bot, {
      method: "POST", headers: { Cookie: cookie, Origin: origin, "Content-Type": "application/json" },
      body: JSON.stringify({ kind: "edit", expected, path: "index.php", text: "updated" }),
    }));
    assert.equal((await post("102", "https://panel.example", discarded)).status, 404);
    assert.equal((await post("101", "https://other.example", discarded)).status, 403);
    assert.equal((await post("101", "https://panel.example", base)).status, 409);
    assert.equal((await post("101", "https://panel.example", restored)).status, 200);
    const loaded = await handler(new Request("https://panel.example/v1/draft?botId=101&path=index.php",
      { headers: { Cookie: cookie } }));
    assert.equal(releaseManifest(output, "101", first.revision()).files[0].origin, "private");
    assert.equal((await loaded.json()).text, "updated");

  } finally {
    await rm(root, { recursive: true, force: true });
  }
});
