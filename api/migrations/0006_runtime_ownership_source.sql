-- Preserve the source of a completed handoff for target activation checks.
ALTER TABLE runtime_ownership_candidate ADD COLUMN last_source_zone TEXT;
