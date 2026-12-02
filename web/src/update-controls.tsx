import { createEffect, createSignal, For, onCleanup, Show } from "solid-js";
import { listUncertainUpdates, resolveUncertainUpdate, type UncertainUpdate, type UpdateDecision } from "./update-control-api";

function listError(status: number) {
  return status === 404 || status === 405 || status === 501
    ? "Uncertain update controls are unavailable on this agent; older agents may not support them."
    : "Could not check uncertain updates. The service may be unavailable; try again.";
}

function confirmDecision(updateId: string, decision: UpdateDecision) {
  const action = decision === "retry"
    ? "Queue this update to run again? Previous effects may already have occurred and can be repeated."
    : "Acknowledge this update as complete without retrying? Its previous outcome is unknown.";
  return window.confirm(`Update ${updateId}\n\n${action}`);
}

function createUpdateState(props: { botId: string; state: string }) {
  const [updates, setUpdates] = createSignal<UncertainUpdate[]>();
  const [busy, setBusy] = createSignal(false);
  const [message, setMessage] = createSignal("");
  const [error, setError] = createSignal("");
  let generation = 0;
  createEffect(() => {
    props.botId;
    generation += 1;
    setUpdates(undefined); setBusy(false); setMessage(""); setError("");
  });
  onCleanup(() => { generation += 1; });

  async function load(botId: string, current: number) {
    const result = await listUncertainUpdates(botId);
    if (generation !== current || props.botId !== botId) return;
    if (!result.ok) { setUpdates(undefined); setError(listError(result.status)); return; }
    setUpdates(result.data.uncertain);
  }

  async function check() {
    const botId = props.botId, current = generation;
    setBusy(true); setError(""); setMessage("");
    await load(botId, current);
    if (generation === current && props.botId === botId) setBusy(false);
  }

  async function resolve(updateId: string, decision: UpdateDecision) {
    if (busy() || props.state !== "stopped" || !confirmDecision(updateId, decision)) return;
    if (props.state !== "stopped") return;
    const botId = props.botId, current = generation;
    setBusy(true); setError(""); setMessage("");
    const result = await resolveUncertainUpdate(botId, updateId, decision);
    if (generation !== current || props.botId !== botId) return;
    if (!result.ok) {
      setUpdates(undefined);
      setError("The decision could not be confirmed and may have been applied. Check updates again before taking further action.");
      setBusy(false); return;
    }
    setMessage(decision === "retry" ? "Update queued for retry." : "Update acknowledged without retry.");
    await load(botId, current);
    if (generation === current && props.botId === botId) setBusy(false);
  }
  return { updates, busy, message, error, check, resolve };
}

export function UpdateControls(props: { botId: string; state: string }) {
  const controls = createUpdateState(props);
  return <section aria-labelledby="uncertain-updates-title" style={{ padding: "1rem", display: "grid", gap: ".75rem" }}>
    <h3 id="uncertain-updates-title" style={{ margin: "0" }}>Uncertain Telegram updates</h3>
    <p>These updates may have already had effects, but their outcomes are unknown. Retrying can repeat those effects.</p>
    <div><button type="button" disabled={controls.busy()} onClick={() => void controls.check()}>
      {controls.busy() ? "Working…" : "Check uncertain updates"}
    </button></div>
    <Show when={props.state !== "stopped"}><p>Stop the bot before resolving an update. Current displayed state: {props.state}.</p></Show>
    <Show when={controls.message()}><p role="status">{controls.message()}</p></Show>
    <Show when={controls.error()}><p class="error" role="alert">{controls.error()}</p></Show>
    <Show when={controls.updates()}>{(items) => <>
      <Show when={items().length > 0} fallback={<p>No uncertain updates found.</p>}>
        <p>Showing up to 100 updates. Acknowledge marks an update complete without running it again.</p>
        <ul class="listing">
          <For each={items()}>{(item) => <li style={{ padding: ".75rem 0", display: "grid", gap: ".5rem" }}>
            <div>Update ID: <span class="mono">{item.updateId}</span></div>
            <p>Started: <time dateTime={new Date(item.startedAt * 1000).toISOString()}>
              {new Date(item.startedAt * 1000).toLocaleString()}
            </time> <span class="mono">(Unix seconds: {item.startedAt})</span></p>
            <div style={{ display: "flex", "flex-wrap": "wrap", gap: ".5rem" }}>
              <button type="button" aria-label={`Retry update ${item.updateId}`} disabled={controls.busy() || props.state !== "stopped"} onClick={() => void controls.resolve(item.updateId, "retry")}>Retry</button>
              <button type="button" aria-label={`Acknowledge update ${item.updateId}`} disabled={controls.busy() || props.state !== "stopped"} onClick={() => void controls.resolve(item.updateId, "acknowledge")}>Acknowledge</button>
            </div>
          </li>}</For>
        </ul>
      </Show>
    </>}</Show>
  </section>;
}
