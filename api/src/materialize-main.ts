import { materializeRelease } from "./materialize-release.js";
import { pilotBotIds } from "./pilot-bots.js";

const [bot, revision, repositories, output, shared] = process.argv.slice(2);
if (!bot || !pilotBotIds.has(bot) || !revision || !repositories || !output || !shared) {
  throw new Error("Expected approved bot ID, commit ID, repository root, output root and shared artifact root");
}
console.log(JSON.stringify(await materializeRelease({ repositories, output, shared }, bot, revision)));
