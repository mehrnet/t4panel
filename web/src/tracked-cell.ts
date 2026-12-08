import type { CellEdit } from "./database-cell";
import { createTrackedOperation } from "./tracked-operation";
import { submitTrackedCell, type TrackedCellEdit } from "./tracked-write-api";

type Callbacks = {
  error: (message: string) => void; expired: () => void;
  complete: (edit: CellEdit, value: string | null, next: () => void) => void;
  started: () => void; finished: () => void;
};
type Context = { edit: CellEdit; value: string | null; next: () => void };

export function createTrackedCell(callbacks: Callbacks) {
  const tracker = createTrackedOperation<Context>({
    ...callbacks, label: "save",
    complete: ({ edit, value, next }, affectedRows) => {
      if (affectedRows === 1) callbacks.complete(edit, value, next);
      else callbacks.error(affectedRows === 0 ? "No changed row was reported. Refresh and inspect the data before retrying."
        : "An unexpected row count was reported. Refresh and inspect the data before retrying.");
    },
  });
  return {
    operation: tracker.operation, busy: tracker.busy,
    clear: () => tracker.clear(), check: () => tracker.check(),
    submit: (edit: CellEdit, change: TrackedCellEdit, next: () => void) =>
      tracker.submit(edit.botId, { edit, value: change.value, next }, (id) => submitTrackedCell(edit.botId, id, change)),
  };
}
