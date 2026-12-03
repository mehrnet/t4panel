-- Used only inside atomic D1 batches; a failed check rolls the whole batch back.
CREATE TABLE IF NOT EXISTS runtime_ownership_batch_guard (
  valid INTEGER NOT NULL CHECK (valid = 1)
);
