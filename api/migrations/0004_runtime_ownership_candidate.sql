-- Offline candidate only. This table is not connected to live placement or runtimes.
CREATE TABLE IF NOT EXISTS runtime_ownership_candidate (
  bot TEXT PRIMARY KEY,
  owner_zone TEXT NOT NULL,
  epoch INTEGER NOT NULL CHECK (epoch >= 1 AND epoch <= 9007199254740991),
  phase TEXT NOT NULL CHECK (phase IN ('active', 'fencing', 'fenced')),
  target_zone TEXT,
  operation_id TEXT,
  last_operation_id TEXT,
  CHECK ((phase = 'active' AND target_zone IS NULL AND operation_id IS NULL)
      OR (phase IN ('fencing', 'fenced') AND target_zone IS NOT NULL AND operation_id IS NOT NULL))
);
