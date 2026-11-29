import { activateRelease } from "./activate-release.js";
import { pilotBotIds } from "./pilot-bots.js";

const [bot, revision, expected, repositories, output, ...entrypoints] = process.argv.slice(2);
if (!bot || !pilotBotIds.has(bot) || !revision || !expected || !repositories || !output || !entrypoints.length) {
  throw new Error("Expected approved bot ID, revision, expected active revision or initial, repositories, output, and PHP entrypoints");
}
console.log(JSON.stringify(await activateRelease({
  bot, revision, expectedActive: expected === "initial" ? null : expected,
  repositories, output, entrypoints,
})));
