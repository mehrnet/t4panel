import { readFile } from "node:fs/promises";
import { pilotBotIds } from "./pilot-bots.js";
import { publishFiles } from "./publish-files.js";

const [bot, stateRoot, metadata, review, output] = process.argv.slice(2);
if (!bot || !pilotBotIds.has(bot) || !stateRoot || !metadata || !review || !output) {
  throw new Error("Expected approved bot ID, state root, deployment JSON, review JSON, and export root");
}
await publishFiles(output, stateRoot, bot,
  JSON.parse(await readFile(metadata, "utf8")),
  JSON.parse(await readFile(review, "utf8")));
