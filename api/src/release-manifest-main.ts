import { pilotBotIds } from "./pilot-bots.js";
import { releaseManifest } from "./release-manifest.js";

const [bot, repositoryRoot, revision] = process.argv.slice(2);
if (!bot || !pilotBotIds.has(bot) || !repositoryRoot || !revision) {
  throw new Error("Expected approved bot ID, repository root, and full commit ID");
}
console.log(JSON.stringify(releaseManifest(repositoryRoot, bot, revision), null, 2));
