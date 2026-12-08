import { createSignal, onCleanup } from "solid-js";
import type { Result } from "./api";
import type { CellEdit } from "./database-cell";
import { readTrackedWrite, submitTrackedCell, type TrackedCellEdit, type TrackedWrite } from "./tracked-write-api";
import { newTrackedOperation, rememberTrackedOperation } from "./tracked-write-state";

type Callbacks = {
  error: (message: string) => void; expired: () => void;
  complete: (edit: CellEdit, value: string | null, next: () => void) => void;
  started: () => void; finished: () => void;
};

class TrackedCell {
  private readonly callbacks: Callbacks;
  private readonly id = createSignal("");
  private readonly running = createSignal(false);
  private alive = true;
  private edit?: CellEdit;
  private value: string | null = null;
  private next = () => {};
  readonly operation = this.id[0];
  readonly busy = this.running[0];
  constructor(callbacks: Callbacks) { this.callbacks = callbacks; }
  dispose() { this.alive = false; }
  clear() { this.id[1](""); }

  private apply(result: Result<TrackedWrite>) {
    if (!this.alive) return;
    if (!result.ok) {
      if (result.status === 401) this.callbacks.expired();
      this.callbacks.error(`The save may have started. Check operation ${this.operation()} before retrying.`);
    } else if (result.data.status === "completed" && result.data.affectedRows === 1 && this.edit) {
      this.clear(); this.callbacks.complete(this.edit, this.value, this.next);
    } else if (result.data.status === "completed" && result.data.affectedRows === 0) {
      this.clear(); this.callbacks.error("No changed row was reported. Refresh and inspect the data before retrying.");
    } else {
      this.callbacks.error(`The save outcome is not confirmed. Check operation ${this.operation()} before retrying.`);
    }
  }

  async submit(edit: CellEdit, change: TrackedCellEdit, next: () => void) {
    let id: string;
    try { id = newTrackedOperation(); rememberTrackedOperation(edit.botId, id); }
    catch { this.callbacks.error("Could not create an operation ID. The edit was not sent."); return; }
    this.edit = edit; this.value = change.value; this.next = next; this.id[1](id);
    this.running[1](true); this.callbacks.started();
    try {
      let result = await submitTrackedCell(edit.botId, id, change);
      if (!result.ok || result.data.status === "unconfirmed") {
        await new Promise((resolve) => setTimeout(resolve, 300));
        const checked = await readTrackedWrite(edit.botId, id);
        if (checked.ok) result = checked;
      }
      this.apply(result);
    } catch { if (this.alive) this.callbacks.error(`The save may have started. Check operation ${id} before retrying.`); }
    finally { if (this.alive) this.running[1](false); this.callbacks.finished(); }
  }

  async check() {
    const edit = this.edit, id = this.operation();
    if (!edit || !id || this.busy()) return;
    this.running[1](true); this.callbacks.started();
    try { this.apply(await readTrackedWrite(edit.botId, id)); }
    finally { if (this.alive) this.running[1](false); this.callbacks.finished(); }
  }
}

export function createTrackedCell(callbacks: Callbacks) {
  const tracker = new TrackedCell(callbacks);
  onCleanup(() => tracker.dispose());
  return tracker;
}
