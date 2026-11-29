import { writeFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { pilotBotIds } from "./pilot-bots.js";

const [source, destination, ...extra] = process.argv.slice(2);
if (!source || !destination || extra.length) throw new Error("Expected source SQLite and new SQL output paths");
const db = new DatabaseSync(source, { readOnly: true });
try {
  const statements = db.prepare("SELECT bot, digest FROM bot_credentials ORDER BY bot").all()
    .filter((row) => typeof row.bot === "string" && pilotBotIds.has(row.bot))
    .map(({ bot, digest }) => {
      if (typeof digest !== "string" || !/^[a-f0-9]{64}$/.test(digest)) throw new Error("Invalid stored digest");
      return `INSERT INTO bot_credentials (bot, digest) VALUES ('${bot}', '${digest}') ON CONFLICT(bot) DO NOTHING;`;
    });
  if (!statements.length) throw new Error("No approved bot credentials in source database");
  writeFileSync(destination, statements.join("\n") + "\n", { mode: 0o600, flag: "wx" });
} finally {
  db.close();
}
