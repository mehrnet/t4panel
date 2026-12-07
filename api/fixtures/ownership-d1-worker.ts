/** Local-only Worker fixture. It must never be published. */
import { activatePlacement } from "../src/runtime-ownership-placement.js";
import { signFenceProof } from "../src/runtime-ownership-proof.js";
import { targetPlacementDigest } from "../src/runtime-target-placement.js";
import { confirmTargetActive } from "../src/runtime-ownership-activation.js";

const bot = "8863203143", peer = "8973044179", id = "a".repeat(32);
const key = new Uint8Array(32).fill(7);
const placement = { bot, zone: "pasta", domain: "8863203143.pasta.test", packageKey: "mirzabot",
  packageVersion: "1.2.0", runtimeEvidence: "b".repeat(64) };

function check(value: unknown, message: string): asserts value {
  if (!value) throw new Error(message);
}

async function exercise(db: any, schema: string) {
  const proof = { bot, source: "pizza", target: "pasta", epoch: 2, operation: id,
    kind: "target_ready" as const, evidence: await targetPlacementDigest(placement) };
  for (const sql of JSON.parse(schema) as string[]) await db.prepare(sql).run();
  await db.batch([
    db.prepare(`INSERT INTO bot_placements(bot,zone,domain,status,source_updated_at)
      VALUES(?, 'pizza', '8863203143.pizza.test', 'live', 42), (?, 'pizza', '8973044179.pizza.test', 'live', 42)`)
      .bind(bot, peer),
    db.prepare(`INSERT INTO runtime_ownership_candidate(bot,owner_zone,epoch,phase,target_zone,operation_id)
      VALUES(?, 'pizza', 2, 'fenced', 'pasta', ?)`).bind(bot, id),
  ]);
  const tag = await signFenceProof(proof, key);
  let rejected = false;
  try { await activatePlacement(db, proof, tag, placement, async () => key, async () => false); } catch { rejected = true; }
  check(rejected, "unverified target evidence was accepted");
  check((await db.prepare("SELECT phase FROM runtime_ownership_candidate WHERE bot=?").bind(bot).first()).phase === "fenced",
    "unverified evidence changed ownership");
  await db.prepare("UPDATE bot_placements SET zone='sushi' WHERE bot=?").bind(bot).run();
  rejected = false;
  try { await activatePlacement(db, proof, tag, placement, async () => key, async () => true); } catch { rejected = true; }
  check(rejected, "stale placement was accepted");
  check((await db.prepare("SELECT phase FROM runtime_ownership_candidate WHERE bot=?").bind(bot).first()).phase === "fenced",
    "failed activation changed ownership");
  await db.prepare("UPDATE bot_placements SET zone='pizza' WHERE bot=?").bind(bot).run();
  await db.prepare("UPDATE bot_placements SET domain='8863203143.PASTA.test.' WHERE bot=?").bind(peer).run();
  rejected = false;
  try { await activatePlacement(db, proof, tag, placement, async () => key, async () => true); } catch { rejected = true; }
  check(rejected, "conflicting target hostname was accepted");
  check((await db.prepare("SELECT domain FROM bot_placements WHERE bot=?").bind(bot).first()).domain === "8863203143.pizza.test",
    "conflicting hostname changed source metadata");
  await db.prepare("UPDATE bot_placements SET domain='8973044179.pizza.test' WHERE bot=?").bind(peer).run();
  await db.prepare("DROP TABLE runtime_ownership_batch_guard").run();
  await db.prepare("CREATE TABLE runtime_ownership_batch_guard(valid INTEGER NOT NULL CHECK(valid=0))").run();
  rejected = false;
  try { await activatePlacement(db, proof, tag, placement, async () => key, async () => true); } catch { rejected = true; }
  check(rejected, "injected final guard failure was accepted");
  check((await db.prepare("SELECT zone FROM bot_placements WHERE bot=?").bind(bot).first()).zone === "pizza",
    "failed batch did not roll back placement");
  check((await db.prepare("SELECT phase FROM runtime_ownership_candidate WHERE bot=?").bind(bot).first()).phase === "fenced",
    "failed batch did not roll back ownership");
  await db.prepare("DROP TABLE runtime_ownership_batch_guard").run();
  await db.prepare("CREATE TABLE runtime_ownership_batch_guard(valid INTEGER NOT NULL CHECK(valid=1))").run();
  const attempts = await Promise.allSettled([activatePlacement(db, proof, tag, placement, async () => key, async () => true),
    activatePlacement(db, proof, tag, placement, async () => key, async () => true)]);
  const successes = attempts.filter((item) => item.status === "fulfilled");
  check(successes.length === 1 && successes[0].status === "fulfilled", "concurrent activation was not exclusive");
  const result = successes[0].value as { owner_zone?: string; epoch?: number };
  check(result.owner_zone === "pasta" && result.epoch === 3, "ownership activation result is invalid");
  check((await db.prepare("SELECT zone FROM bot_placements WHERE bot=?").bind(bot).first()).zone === "pasta",
    "placement did not follow ownership");
  const metadata = await db.prepare("SELECT domain,status,package_key,package_version,source_updated_at FROM bot_placements WHERE bot=?")
    .bind(bot).first();
  check(metadata.domain === placement.domain && metadata.status === "fenced" && metadata.package_key === placement.packageKey
    && metadata.package_version === placement.packageVersion && metadata.source_updated_at === null,
    "target metadata did not follow ownership");
  const running = { ...proof, kind: "target_running" as const, epoch: 3, evidence: "c".repeat(64) };
  const runningTag = await signFenceProof(running, key);
  const wrongSource = { ...running, source: "sushi" };
  check(await confirmTargetActive(db, wrongSource, await signFenceProof(wrongSource, key), async () => key, async () => true) === null,
    "wrong source activated the target");
  rejected = false;
  try { await confirmTargetActive(db, running, runningTag, async () => key, async () => false); } catch { rejected = true; }
  check(rejected, "unverified target activation was accepted");
  check((await db.prepare("SELECT status FROM bot_placements WHERE bot=?").bind(bot).first()).status === "fenced",
    "unverified target became live");
  check((await confirmTargetActive(db, running, runningTag, async () => key, async () => true))?.status === "live",
    "verified target activation failed");
  check((await confirmTargetActive(db, running, runningTag, async () => key, async () => true))?.status === "live",
    "repeated target activation was not idempotent");
  check((await db.prepare("SELECT zone FROM bot_placements WHERE bot=?").bind(peer).first()).zone === "pizza",
    "peer placement changed");
  rejected = false;
  try { await activatePlacement(db, proof, tag, placement, async () => key, async () => true); } catch { rejected = true; }
  check(rejected, "stale activation was replayed");
}

export default {
  async fetch(request: Request, env: { DB: any; SCHEMA: string }) {
    if (new URL(request.url).pathname === "/health") return new Response("ready");
    try { await exercise(env.DB, env.SCHEMA); return Response.json({ ok: true }); }
    catch (error) { return Response.json({ ok: false, error: String(error) }, { status: 500 }); }
  },
};
