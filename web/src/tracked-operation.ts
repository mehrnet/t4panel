import { createSignal, onCleanup } from "solid-js";
import type { Result } from "./api";
import { readTrackedWrite, type TrackedWrite } from "./tracked-write-api";
import { newTrackedOperation, rememberTrackedOperation } from "./tracked-write-state";

type Callbacks<T> = {
  label: "save" | "delete"; error: (message: string) => void; expired: () => void;
  complete: (context: T, affectedRows: number) => void; started: () => void; finished: () => void;
};

class TrackedOperation<T> {
  private readonly callbacks: Callbacks<T>;
  private readonly id = createSignal("");
  private readonly running = createSignal(false);
  private alive = true;
  private context?: T;
  private botId = "";
  readonly operation = this.id[0];
  readonly busy = this.running[0];
  constructor(callbacks: Callbacks<T>) { this.callbacks = callbacks; }
  dispose() { this.alive = false; }
  clear() { this.id[1](""); this.context = undefined; this.botId = ""; }

  private apply(result: Result<TrackedWrite>) {
    if (!this.alive) return;
    if (!result.ok) {
      if (result.status === 401) this.callbacks.expired();
      this.callbacks.error(`The ${this.callbacks.label} may have started. Check operation ${this.operation()} before retrying.`);
    } else if (result.data.status === "completed" && result.data.affectedRows !== null && this.context !== undefined) {
      const context = this.context;
      this.clear(); this.callbacks.complete(context, result.data.affectedRows);
    } else {
      this.callbacks.error(`The ${this.callbacks.label} outcome is not confirmed. Check operation ${this.operation()} before retrying.`);
    }
  }

  async submit(botId: string, context: T, send: (id: string) => Promise<Result<TrackedWrite>>) {
    let id: string;
    try { id = newTrackedOperation(); rememberTrackedOperation(botId, id); }
    catch { this.callbacks.error("Could not create an operation ID. The write was not sent."); return; }
    this.botId = botId; this.context = context; this.id[1](id);
    this.running[1](true); this.callbacks.started();
    try {
      let result = await send(id);
      if (!result.ok || result.data.status === "unconfirmed") {
        await new Promise((resolve) => setTimeout(resolve, 300));
        const checked = await readTrackedWrite(botId, id);
        if (checked.ok) result = checked;
      }
      this.apply(result);
    } catch { if (this.alive) this.callbacks.error(`The ${this.callbacks.label} may have started. Check operation ${id} before retrying.`); }
    finally { if (this.alive) this.running[1](false); this.callbacks.finished(); }
  }

  async check() {
    const botId = this.botId, id = this.operation();
    if (!botId || !id || this.busy()) return;
    this.running[1](true); this.callbacks.started();
    try { this.apply(await readTrackedWrite(botId, id)); }
    finally { if (this.alive) this.running[1](false); this.callbacks.finished(); }
  }
}

export function createTrackedOperation<T>(callbacks: Callbacks<T>) {
  const tracker = new TrackedOperation(callbacks);
  onCleanup(() => tracker.dispose());
  return tracker;
}
