import { randomBytes } from "node:crypto";
import { AccessStore } from "./access-store.js";
import { pilotBotIds } from "./pilot-bots.js";

const [action, bot, ...extra] = process.argv.slice(2);
const database = process.env.T4PANEL_ACCESS_DB;
if (!database || !bot || !pilotBotIds.has(bot) || extra.length || (action !== "rotate" && action !== "revoke")) {
  throw new Error("Set T4PANEL_ACCESS_DB and pass rotate or revoke with an approved pilot bot ID");
}
process.umask(0o077);
const store = new AccessStore(database);
try {
  const password = action === "rotate" ? randomBytes(32).toString("hex") : null;
  store.setBotPassword(bot, password);
  if (password) console.log(JSON.stringify({ username: bot, password }));
} finally {
  store.close();
}
