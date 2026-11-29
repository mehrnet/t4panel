import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import { refreshPlacement } from "../dist/refresh-placement.js";

test("refresh only publishes fresh pilot placements and preserves snapshot on invalid response", async () => {
  const directory = mkdtempSync(join(tmpdir(), "t4panel-refresh-"));
  const db = new DatabaseSync(":memory:");
  try {
    const output = join(directory, "snapshot.json");
    const config = { account: "a".repeat(32), database: "b".repeat(36), token: "fixture", output };
    db.exec(`
      CREATE TABLE zones (id TEXT, last_heartbeat_at INTEGER);
      CREATE TABLE deployments (bot_id TEXT, zone_id TEXT, updated_at INTEGER, status TEXT, creation_type TEXT);
      INSERT INTO zones VALUES ('pizza', 990000);
      INSERT INTO deployments VALUES
        ('8863203143', 'pizza', 980000, 'live', 'bot'),
        ('8973044179', 'pizza', 700000, 'live', 'bot'),
        ('8569497324', 'pizza', 990000, 'live', 'bot');
    `);
    const response = async (url, init) => {
      assert.equal(new URL(url).hostname, "api.cloudflare.com");
      const { sql, params } = JSON.parse(init.body);
      assert.deepEqual(params, ["8863203143", "8973044179"]);
      assert.match(sql.trimStart(), /^SELECT /);
      const results = db.prepare(sql).all(...params);
      assert.equal(results.length, 2);
      return Response.json({ success: true, result: [{ success: true, results }] });
    };
    assert.equal(await refreshPlacement(config, response, () => 1_000_000), 1);
    const original = readFileSync(output, "utf8");
    assert.deepEqual(JSON.parse(original), [{ botId: "8863203143", zoneId: "pizza", confirmedAt: 980000 }]);
    const invalid = () => Response.json({
      success: true,
      result: [{ success: true, results: [{ botId: "8569497324", zoneId: "pizza", confirmedAt: 990000 }] }],
    });
    await assert.rejects(refreshPlacement(config, invalid, () => 1_000_000), /Invalid placement row/);
    assert.equal(readFileSync(output, "utf8"), original);
  } finally {
    db.close();
    rmSync(directory, { recursive: true });
  }
});
