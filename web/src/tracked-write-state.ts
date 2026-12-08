import { createEffect, createSignal } from "solid-js";
import { readTrackedWrite, submitTrackedWrite, type TrackedWrite } from "./tracked-write-api";
import { trackedWriteDiscovery } from "./tracked-write-discovery";

const validId = (id: string) => /^[0-9a-f]{32}$/.test(id);
const storageKey = (botId: string) => `t4panel.last-write.${botId}`;

function stored(botId: string): string[] {
  try {
    const raw = localStorage.getItem(storageKey(botId)) ?? "";
    if (validId(raw)) return [raw];
    if (raw.length > 20000) return [];
    const values: unknown = JSON.parse(raw);
    return Array.isArray(values) ? [...new Set(values.filter((id): id is string => typeof id === "string" && validId(id)))].slice(0, 512) : [];
  } catch { return []; }
}

export function rememberTrackedOperation(botId: string, id: string, current: string[] = []) {
  const history = [...new Set([id, ...stored(botId), ...current])].slice(0, 512);
  try { localStorage.setItem(storageKey(botId), JSON.stringify(history)); } catch { /* IDs remain visible in this tab. */ }
  return history;
}

export function newTrackedOperation() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (v) => v.toString(16).padStart(2, "0")).join("");
}

export function trackedWriteState(bot: () => string, onExpired: () => void) {
  const [id, setId] = createSignal("");
  const [history, setHistory] = createSignal<string[]>([]);
  const [record, setRecord] = createSignal<TrackedWrite>();
  const [message, setMessage] = createSignal("");
  const [checking, setChecking] = createSignal(false);
  createEffect(() => { const entries = stored(bot()); setHistory(entries); setId(entries[0] ?? ""); setRecord(undefined); setMessage(""); setChecking(false); });
  function selectId(value: string) { setId(value); setRecord(undefined); setMessage(""); }
  const discovery = trackedWriteDiscovery(bot, (ids) => {
    const merged = [...new Set([...ids, ...history()])].slice(0, 512);
    setHistory(merged);
    if (!id()) setId(merged[0] ?? "");
  }, onExpired);

  async function submit(sql: string) {
    const botId = bot();
    let operationId: string;
    try { operationId = newTrackedOperation(); }
    catch { setMessage("Could not generate an operation ID. The write was not sent."); return; }
    setId(operationId); setHistory(rememberTrackedOperation(botId, operationId, history())); setRecord(undefined); setMessage("");
    const response = await submitTrackedWrite(botId, operationId, sql);
    if (bot() !== botId || id() !== operationId) return;
    if (response.ok) setRecord(response.data);
    else {
      if (response.status === 401) onExpired();
      setMessage(response.status === 404 || response.status === 405
        ? "This zone does not support tracked writes. No write was sent to the query endpoint."
        : response.status === 429 ? "The zone may be at its write history limit. Check the operation and data before retrying."
        : "The write may have started. Check its operation ID and inspect the data before retrying.");
    }
  }

  async function check() {
    const botId = bot(), operationId = id().trim();
    if (!validId(operationId)) { setMessage("Enter a 32-character lowercase operation ID."); return; }
    setChecking(true); setMessage(""); setRecord(undefined); setHistory(rememberTrackedOperation(botId, operationId, history()));
    const response = await readTrackedWrite(botId, operationId);
    if (bot() === botId && id() === operationId) {
      if (response.ok) setRecord(response.data);
      else { if (response.status === 401) onExpired(); setMessage("The outcome is unavailable. Inspect the data before retrying."); }
      setChecking(false);
    } else if (bot() === botId) setChecking(false);
  }
  return { id, selectId, history, record, message, checking, submit, check, discovery };
}
