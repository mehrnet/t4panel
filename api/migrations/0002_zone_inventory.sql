CREATE TABLE IF NOT EXISTS zones (
  id TEXT PRIMARY KEY,
  botsaz_endpoint TEXT NOT NULL,
  status TEXT NOT NULL,
  last_heartbeat_at INTEGER
);

ALTER TABLE bot_placements ADD COLUMN domain TEXT NOT NULL DEFAULT '';
ALTER TABLE bot_placements ADD COLUMN status TEXT NOT NULL DEFAULT '';
ALTER TABLE bot_placements ADD COLUMN package_key TEXT NOT NULL DEFAULT '';
ALTER TABLE bot_placements ADD COLUMN package_version TEXT NOT NULL DEFAULT '';
ALTER TABLE bot_placements ADD COLUMN source_updated_at INTEGER;
