import { createEffect, createSignal } from "solid-js";
import { readTrackedWrite, submitTrackedWrite, type TrackedWrite } from "./tracked-write-api";

const validId = (id: string) => /^[0-9a-f]{32}$/.test(id);
const storageKey = (botId: string) => `t4panel.last-write.${botId}`;

function stored(botId: string): string {
  try { const id = localStorage.getItem(storageKey(botId)) ?? ""; return validId(id) ? id : ""; }
  catch { return ""; }
}

function remember(botId: string, id: string) {
  try { localStorage.setItem(storageKey(botId), id); } catch { /* ID remains visible in this tab. */ }
}

export function trackedWriteState(bot: () => string, onExpired: () => void) {
  const [id, setId] = createSignal("");
  const [record, setRecord] = createSignal<TrackedWrite>();
  const [message, setMessage] = createSignal("");
  const [checking, setChecking] = createSignal(false);
  createEffect(() => { setId(stored(bot())); setRecord(undefined); setMessage(""); setChecking(false); });

  async function submit(sql: string) {
    const botId = bot();
    let operationId: string;
    try { operationId = Array.from(crypto.getRandomValues(new Uint8Array(16)), (v) => v.toString(16).padStart(2, "0")).join(""); }
    catch { setMessage("Could not generate an operation ID. The write was not sent."); return; }
    setId(operationId); remember(botId, operationId); setRecord(undefined); setMessage("");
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
    setChecking(true); setMessage(""); setRecord(undefined); remember(botId, operationId);
    const response = await readTrackedWrite(botId, operationId);
    if (bot() === botId && id() === operationId) {
      if (response.ok) setRecord(response.data);
      else { if (response.status === 401) onExpired(); setMessage("The outcome is unavailable. Inspect the data before retrying."); }
      setChecking(false);
    } else if (bot() === botId) setChecking(false);
  }
  return { id, setId, record, message, checking, submit, check };
}
