import { createHash, randomBytes, timingSafeEqual } from "node:crypto";
import { DatabaseSync } from "node:sqlite";

function digest(token: string) {
  return createHash("sha256").update(token).digest("hex");
}

export class AccessStore {
  private readonly db: DatabaseSync;

  constructor(path = ":memory:") {
    this.db = new DatabaseSync(path);
    this.db.exec(`
      PRAGMA busy_timeout = 5000;
      CREATE TABLE IF NOT EXISTS grants (
        owner TEXT NOT NULL, bot TEXT NOT NULL, PRIMARY KEY (owner, bot)
      );
      CREATE TABLE IF NOT EXISTS sessions (
        digest TEXT PRIMARY KEY, owner TEXT NOT NULL, expires INTEGER NOT NULL
      );
      CREATE TABLE IF NOT EXISTS bot_credentials (
        bot TEXT PRIMARY KEY, digest TEXT NOT NULL
      );
      CREATE TABLE IF NOT EXISTS login_codes (
        digest TEXT PRIMARY KEY, owner TEXT NOT NULL, bot TEXT NOT NULL, expires INTEGER NOT NULL,
        FOREIGN KEY (owner, bot) REFERENCES grants(owner, bot) ON DELETE CASCADE
      );
    `);
  }

  setBotPassword(bot: string, password: string | null) {
    const owner = "bot:" + bot;
    this.db.exec("BEGIN IMMEDIATE");
    try {
      this.db.prepare("DELETE FROM sessions WHERE owner = ?").run(owner);
      if (password === null) {
        this.db.prepare("DELETE FROM bot_credentials WHERE bot = ?").run(bot);
        this.revoke(owner, bot);
      } else {
        this.db.prepare("INSERT OR IGNORE INTO grants VALUES (?, ?)").run(owner, bot);
        this.db.prepare("INSERT OR REPLACE INTO bot_credentials VALUES (?, ?)").run(bot, digest(password));
      }
      this.db.exec("COMMIT");
    } catch (error) {
      this.db.exec("ROLLBACK");
      throw error;
    }
  }

  authenticateBot(bot: string, password: string, now: number, lifetime: number) {
    // Serialize credential verification and session creation with password rotation.
    this.db.exec("BEGIN IMMEDIATE");
    try {
      const row = this.db.prepare("SELECT digest FROM bot_credentials WHERE bot = ?").get(bot);
      const valid = typeof row?.digest === "string" &&
        timingSafeEqual(Buffer.from(digest(password)), Buffer.from(row.digest));
      const token = valid ? this.createSession("bot:" + bot, now, lifetime) : null;
      this.db.exec("COMMIT");
      return token;
    } catch (error) {
      this.db.exec("ROLLBACK");
      throw error;
    }
  }

  close() { this.db.close(); }

  revoke(owner: string, bot: string) {
    this.db.prepare("DELETE FROM grants WHERE owner = ? AND bot = ?").run(owner, bot);
  }

  bots(owner: string) {
    return this.db.prepare("SELECT bot FROM grants WHERE owner = ? ORDER BY bot")
      .all(owner).map((row) => String(row.bot));
  }

  hasGrant(owner: string, bot: string) {
    return !!this.db.prepare("SELECT 1 FROM grants WHERE owner = ? AND bot = ?").get(owner, bot);
  }

  createSession(owner: string, now: number, lifetime: number) {
    const token = randomBytes(32).toString("hex");
    this.db.prepare("DELETE FROM sessions WHERE expires <= ?").run(now);
    this.db.prepare("INSERT INTO sessions VALUES (?, ?, ?)").run(digest(token), owner, now + lifetime);
    return token;
  }

  sessionOwner(token: string, now: number) {
    const row = this.db.prepare("SELECT owner FROM sessions WHERE digest = ? AND expires > ?")
      .get(digest(token), now);
    return typeof row?.owner === "string" ? row.owner : null;
  }

  enroll(owner: string, bot: string, now: number) {
    const token = randomBytes(32).toString("hex");
    this.db.exec("BEGIN IMMEDIATE");
    try {
      this.db.prepare("INSERT OR IGNORE INTO grants VALUES (?, ?)").run(owner, bot);
      this.db.prepare("DELETE FROM login_codes WHERE expires <= ?").run(now);
      this.db.prepare("INSERT INTO login_codes VALUES (?, ?, ?, ?)").run(digest(token), owner, bot, now + 600_000);
      this.db.exec("COMMIT");
    } catch (error) {
      this.db.exec("ROLLBACK");
      throw error;
    }
    return token;
  }

  redeemCode(token: string, now: number) {
    const row = this.db.prepare("DELETE FROM login_codes WHERE digest = ? AND expires > ? RETURNING owner")
      .get(digest(token), now);
    return typeof row?.owner === "string" ? row.owner : null;
  }
}
