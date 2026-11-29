import { readFile } from "node:fs/promises";
import { importBaseline } from "./import-baseline.js";
import { pilotBotIds } from "./pilot-bots.js";

const [bot, stateRoot, metadata, review, output] = process.argv.slice(2);
if (!bot || !pilotBotIds.has(bot) || !stateRoot || !metadata || !review || !output) {
  throw new Error("Expected approved bot ID, state root, deployment JSON, review JSON, and repository root");
}
const revision = await importBaseline(output, stateRoot, bot,
  JSON.parse(await readFile(metadata, "utf8")),
  JSON.parse(await readFile(review, "utf8")));
console.log(revision);
