import { createEffect, createSignal, onCleanup, onMount, Show } from "solid-js";
import { readTrackedHistory, trackedWriteAttempt } from "./tracked-write-api";

type Snapshot = { count: number; limit: number };
type Props = { botId: string; availability: () => string };

export function TrackedWriteCapacity(props: Props) {
  const [snapshot, setSnapshot] = createSignal<Snapshot>();
  const [checking, setChecking] = createSignal(false);
  const [unavailable, setUnavailable] = createSignal(false);
  let generation = 0, alive = true, timer: ReturnType<typeof setTimeout> | undefined;

  async function refresh() {
    if (props.availability() !== "available") return;
    const bot = props.botId, current = ++generation;
    setChecking(true);
    const result = await readTrackedHistory(bot).catch(() => ({ ok: false, status: 0 } as const));
    if (!alive || current !== generation || bot !== props.botId || props.availability() !== "available") return;
    setChecking(false); setUnavailable(!result.ok);
    if (result.ok) setSnapshot({ count: result.data.operationIds.length, limit: result.data.limit });
  }

  function schedule(event?: Event) {
    if (event instanceof CustomEvent && event.detail !== props.botId) return;
    clearTimeout(timer);
    timer = setTimeout(() => void refresh(), 400);
  }

  createEffect(() => {
    props.botId; const available = props.availability();
    generation++; clearTimeout(timer); setSnapshot(undefined); setChecking(false); setUnavailable(false);
    if (available === "available") void refresh();
  });
  onMount(() => {
    window.addEventListener(trackedWriteAttempt, schedule);
    window.addEventListener("focus", schedule);
    const interval = setInterval(() => { if (document.visibilityState === "visible") schedule(); }, 60000);
    onCleanup(() => { alive = false; generation++; clearTimeout(timer); clearInterval(interval);
      window.removeEventListener(trackedWriteAttempt, schedule); window.removeEventListener("focus", schedule); });
  });

  const near = () => { const value = snapshot(); return !!value && value.count * 5 >= value.limit * 4; };
  const title = () => unavailable() ? "Write history could not be refreshed. Click to retry."
    : near() ? "Write history is near or at its limit. New tracked writes stop at the limit; contact your administrator. Click to refresh."
    : "Saved tracked write operations from the last check. Click to refresh.";
  const full = () => { const value = snapshot(); return !!value && value.count === value.limit; };
  const prefix = () => unavailable() ? "History unavailable" : full() ? "History full" : near() ? "History near limit" : "History";
  const short = () => unavailable() ? "Unavailable" : full() ? "Full" : near() ? "Near" : "";
  const count = () => snapshot() && !unavailable() ? `${snapshot()!.count} / ${snapshot()!.limit}` : "";
  return <Show when={props.availability() === "available" && (snapshot() || unavailable())}>
    <button class="database-write-capacity" classList={{ "is-near": near(), "is-unavailable": unavailable() }}
      type="button" aria-label={`${prefix()} ${count()}`.trim()} title={title()} disabled={checking()} onClick={() => void refresh()}>
      <span class="database-capacity-long" aria-hidden="true">{prefix()}</span>
      <span class="database-capacity-short" aria-hidden="true">{short()}</span>
      <Show when={count()}><span aria-hidden="true">{count()}</span></Show>
    </button>
  </Show>;
}
