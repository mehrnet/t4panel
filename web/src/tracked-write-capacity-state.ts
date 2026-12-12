import { createEffect, createSignal, onCleanup, onMount } from "solid-js";
import { readTrackedHistory, trackedWriteAttempt } from "./tracked-write-api";

type Snapshot = { count: number; limit: number };

export function trackedWriteCapacity(botId: () => string, availability: () => string) {
  const [snapshot, setSnapshot] = createSignal<Snapshot>();
  const [checking, setChecking] = createSignal(false);
  const [unavailable, setUnavailable] = createSignal(false);
  let generation = 0, alive = true, timer: ReturnType<typeof setTimeout> | undefined;

  async function refresh() {
    if (availability() !== "available") return;
    const bot = botId(), current = ++generation;
    setChecking(true);
    const result = await readTrackedHistory(bot).catch(() => ({ ok: false, status: 0 } as const));
    if (!alive || current !== generation || bot !== botId() || availability() !== "available") return;
    setChecking(false); setUnavailable(!result.ok);
    if (result.ok) setSnapshot({ count: result.data.operationIds.length, limit: result.data.limit });
  }

  function schedule(event?: Event) {
    if (event instanceof CustomEvent && event.detail !== botId()) return;
    clearTimeout(timer);
    timer = setTimeout(() => void refresh(), 400);
  }

  createEffect(() => {
    botId(); const available = availability();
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
  return { snapshot, checking, unavailable, refresh };
}
