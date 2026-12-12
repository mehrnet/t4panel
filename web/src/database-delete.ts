import { createSignal } from "solid-js";
import { deleteDatabaseRows } from "./api";
import { writeOutcomeUnknown, writeOutcomeWarning } from "./database-write";
import { createTrackedOperation } from "./tracked-operation";
import { submitTrackedBatch, type TrackedBatchDelete } from "./tracked-write-api";
import type { trackedWriteAvailability } from "./tracked-write-availability";

type Options = {
  bot: () => string; table: () => string; columns: () => string[];
  selected: () => Map<string, (string | null)[]>; clear: () => void;
  tracking: ReturnType<typeof trackedWriteAvailability>; blocked: () => boolean;
  deleting: (value: boolean) => void; expired: () => void; refresh: () => void;
};

class DatabaseDelete {
  private readonly options: Options;
  private readonly message = createSignal("");
  private readonly tracker: ReturnType<typeof createTrackedOperation<number>>;
  readonly error = this.message[0];
  constructor(options: Options) {
    this.options = options;
    this.tracker = createTrackedOperation<number>({
      label: "delete", error: this.message[1], expired: options.expired,
      started: () => options.deleting(true), finished: () => options.deleting(false),
      complete: (count, affected) => {
        if (count === affected) { options.clear(); options.refresh(); }
        else this.message[1]("An unexpected row count was reported. Refresh and inspect the data before retrying.");
      },
    });
  }
  operation() { return this.tracker.operation(); }
  check() { return this.tracker.check(); }
  dismiss() {
    if (!this.operation() || this.tracker.busy()) return;
    this.tracker.clear(); this.message[1](""); this.options.clear(); this.options.refresh();
  }

  async remove() {
    const options = this.options, selected = [...options.selected().values()];
    if (options.blocked() || !selected.length || selected.length > 100) return;
    const capability = options.tracking();
    if (capability === "loading" || capability === "unknown") {
      this.message[1]("Write tracking is unavailable. Try again when the zone can be checked."); return;
    }
    if (!window.confirm(`Delete ${selected.length} selected row(s)? This cannot be undone.`) || options.blocked()) return;
    const bot = options.bot();
    const batch: TrackedBatchDelete = { table: options.table(), rows: selected.map((row) =>
      Object.fromEntries(options.columns().map((column, index) => [column, row[index] ?? null]))) };
    this.message[1]("");
    if (capability === "available") {
      void this.tracker.submit(bot, selected.length, (id) => submitTrackedBatch(bot, id, batch));
      return;
    }
    await this.untracked(bot, batch);
  }

  private async untracked(bot: string, batch: TrackedBatchDelete) {
    this.options.deleting(true);
    try {
      const result = await deleteDatabaseRows(bot, batch.table, batch.rows);
      if (!result.ok) {
        if (result.status === 401) this.options.expired();
        else this.message[1](result.error === "session_moved_retry" ? "Your bot moved to another zone. Try deleting again."
          : result.status === 409 ? "A selected row changed; refresh and select again."
          : writeOutcomeUnknown(result.status) ? writeOutcomeWarning
          : "Delete was rejected. Refresh and check the rows before retrying.");
        return;
      }
      this.options.clear(); this.options.refresh();
    } finally { this.options.deleting(false); }
  }
}

export function createDatabaseDelete(options: Options) {
  return new DatabaseDelete(options);
}
