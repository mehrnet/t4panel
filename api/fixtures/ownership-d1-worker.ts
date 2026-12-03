/** Local-only Worker fixture. It must never be published. */
import { activatePlacement } from "../src/runtime-ownership-placement.js";
import { signFenceProof } from "../src/runtime-ownership-proof.js";

const bot = "8863203143", peer = "8973044179", id = "a".repeat(32);
const key = new Uint8Array(32).fill(7);
const proof = { bot, source: "pizza", target: "pasta", epoch: 2, operation: id,
  kind: "target_ready" as const, evidence: "b".repeat(64) };

function check(value: unknown, message: string): asserts value {
  if (!value) throw new Error(message);
}

async function exercise(db: any) {
  await db.batch([
    db.prepare("CREATE TABLE bot_placements(bot TEXT PRIMARY KEY, zone TEXT NOT NULL)"),
    db.prepare(`CREATE TABLE runtime_ownership_candidate(bot TEXT PRIMARY KEY, owner_zone TEXT NOT NULL,
      epoch INTEGER NOT NULL, phase TEXT NOT NULL, target_zone TEXT, operation_id TEXT, last_operation_id TEXT)`),
    db.prepare("CREATE TABLE runtime_ownership_batch_guard(valid INTEGER NOT NULL CHECK(valid=1))"),
  ]);
  await db.batch([
    db.prepare("INSERT INTO bot_placements(bot,zone) VALUES(?, 'pizza'), (?, 'pizza')").bind(bot, peer),
    db.prepare(`INSERT INTO runtime_ownership_candidate(bot,owner_zone,epoch,phase,target_zone,operation_id)
      VALUES(?, 'pizza', 2, 'fenced', 'pasta', ?)`).bind(bot, id),
  ]);
  const tag = await signFenceProof(proof, key);
  let rejected = false;
  try { await activatePlacement(db, proof, tag, async () => key, async () => false); } catch { rejected = true; }
  check(rejected, "unverified target evidence was accepted");
  check((await db.prepare("SELECT phase FROM runtime_ownership_candidate WHERE bot=?").bind(bot).first()).phase === "fenced",
    "unverified evidence changed ownership");
  await db.prepare("UPDATE bot_placements SET zone='sushi' WHERE bot=?").bind(bot).run();
  rejected = false;
  try { await activatePlacement(db, proof, tag, async () => key, async () => true); } catch { rejected = true; }
  check(rejected, "stale placement was accepted");
  check((await db.prepare("SELECT phase FROM runtime_ownership_candidate WHERE bot=?").bind(bot).first()).phase === "fenced",
    "failed activation changed ownership");
  await db.prepare("UPDATE bot_placements SET zone='pizza' WHERE bot=?").bind(bot).run();
  await db.prepare("DROP TABLE runtime_ownership_batch_guard").run();
  await db.prepare("CREATE TABLE runtime_ownership_batch_guard(valid INTEGER NOT NULL CHECK(valid=0))").run();
  rejected = false;
  try { await activatePlacement(db, proof, tag, async () => key, async () => true); } catch { rejected = true; }
  check(rejected, "injected final guard failure was accepted");
  check((await db.prepare("SELECT zone FROM bot_placements WHERE bot=?").bind(bot).first()).zone === "pizza",
    "failed batch did not roll back placement");
  check((await db.prepare("SELECT phase FROM runtime_ownership_candidate WHERE bot=?").bind(bot).first()).phase === "fenced",
    "failed batch did not roll back ownership");
  await db.prepare("DROP TABLE runtime_ownership_batch_guard").run();
  await db.prepare("CREATE TABLE runtime_ownership_batch_guard(valid INTEGER NOT NULL CHECK(valid=1))").run();
  const attempts = await Promise.allSettled([activatePlacement(db, proof, tag, async () => key, async () => true),
    activatePlacement(db, proof, tag, async () => key, async () => true)]);
  const successes = attempts.filter((item) => item.status === "fulfilled");
  check(successes.length === 1 && successes[0].status === "fulfilled", "concurrent activation was not exclusive");
  const result = successes[0].value as { owner_zone?: string; epoch?: number };
  check(result.owner_zone === "pasta" && result.epoch === 3, "ownership activation result is invalid");
  check((await db.prepare("SELECT zone FROM bot_placements WHERE bot=?").bind(bot).first()).zone === "pasta",
    "placement did not follow ownership");
  check((await db.prepare("SELECT zone FROM bot_placements WHERE bot=?").bind(peer).first()).zone === "pizza",
    "peer placement changed");
  rejected = false;
  try { await activatePlacement(db, proof, tag, async () => key, async () => true); } catch { rejected = true; }
  check(rejected, "stale activation was replayed");
}

export default {
  async fetch(request: Request, env: { DB: any }) {
    if (new URL(request.url).pathname === "/health") return new Response("ready");
    try { await exercise(env.DB); return Response.json({ ok: true }); }
    catch (error) { return Response.json({ ok: false, error: String(error) }, { status: 500 }); }
  },
};
