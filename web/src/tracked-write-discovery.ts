import { createEffect, createSignal, onCleanup } from "solid-js";
import { readTrackedHistory } from "./tracked-write-api";

export function trackedWriteDiscovery(bot: () => string, merge: (ids: string[]) => void, expired: () => void) {
  const [finding, setFinding] = createSignal(false);
  const [message, setMessage] = createSignal("");
  let generation = 0;
  createEffect(() => { bot(); generation++; setFinding(false); setMessage(""); });
  onCleanup(() => { generation++; });
  async function find() {
    if (finding()) return;
    const botId = bot(), current = generation;
    setFinding(true); setMessage("");
    const result = await readTrackedHistory(botId).catch(() => ({ ok: false, status: 0 } as const));
    if (bot() !== botId || generation !== current) return;
    setFinding(false);
    if (!result.ok) {
      if (result.status === 401) expired();
      setMessage(result.status === 404 ? "This zone does not provide saved operation IDs."
        : "Saved operation IDs could not be loaded from this zone.");
      return;
    }
    merge(result.data.operationIds);
    setMessage(`Found ${result.data.operationIds.length} operation ID(s) on this zone.`);
  }
  return { finding, message, find };
}
