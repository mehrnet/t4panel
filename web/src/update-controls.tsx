import { createEffect, createSignal, For, onCleanup, Show } from "solid-js";
import { getUpdateStatus, listUncertainUpdates, resolveUncertainUpdate, type UncertainUpdate, type UnverifiedReceipt, type UpdateDecision, type UpdateStatus } from "./update-control-api";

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

function createUpdateStatus(props: { botId: string }) {
  const [status, setStatus] = createSignal<UpdateStatus>();
  const [error, setError] = createSignal("");
  let generation = 0;
  createEffect(() => { props.botId; generation += 1; setStatus(undefined); setError(""); });
  onCleanup(() => { generation += 1; });
  function invalidate() {
    setStatus(undefined);
    setError("Check again for the current update status.");
  }
  async function load() {
    const botId = props.botId, current = generation;
    setStatus(undefined); setError("");
    const result = await getUpdateStatus(botId);
    if (generation !== current || props.botId !== botId) return;
    if (result.ok) { setStatus(result.data); return; }
    setError(result.status === 404 || result.status === 405 || result.status === 501
      ? "Update status is unavailable on this agent; older agents may not support it."
      : "Could not check update status. The service may be unavailable; try again.");
  }
  return { status, error, load, invalidate };
}

function createUpdateState(props: { botId: string; state: string }) {
  const updateStatus = createUpdateStatus(props);
  const [updates, setUpdates] = createSignal<UncertainUpdate[]>();
  const [unverified, setUnverified] = createSignal<UnverifiedReceipt[]>();
  const [busy, setBusy] = createSignal(false);
  const [message, setMessage] = createSignal("");
  const [error, setError] = createSignal("");
  let generation = 0;
  createEffect(() => {
    props.botId;
    generation += 1;
    setUpdates(undefined); setUnverified(undefined); setBusy(false); setMessage(""); setError("");
  });
  onCleanup(() => { generation += 1; });

  async function load(botId: string, current: number) {
    const result = await listUncertainUpdates(botId);
    if (generation !== current || props.botId !== botId) return;
    if (!result.ok) { setUpdates(undefined); setUnverified(undefined); setError(listError(result.status)); return; }
    setUpdates(result.data.uncertain);
    setUnverified(result.data.unverifiedReceipts);
  }

  async function check() {
    const botId = props.botId, current = generation;
    setBusy(true); setError(""); setMessage("");
    await Promise.all([load(botId, current), updateStatus.load()]);
    if (generation === current && props.botId === botId) setBusy(false);
  }

  async function resolve(updateId: string, decision: UpdateDecision) {
    if (busy() || props.state !== "stopped" || !confirmDecision(updateId, decision)) return;
    if (props.state !== "stopped") return;
    const botId = props.botId, current = generation;
    setBusy(true); setError(""); setMessage(""); updateStatus.invalidate();
    const result = await resolveUncertainUpdate(botId, updateId, decision);
    if (generation !== current || props.botId !== botId) return;
    if (!result.ok) {
      setUpdates(undefined);
      setUnverified(undefined);
      setError("The decision could not be confirmed and may have been applied. Check updates again before taking further action.");
      setBusy(false); return;
    }
    setMessage(decision === "retry" ? "Update queued for retry." : "Update acknowledged without retry.");
    await Promise.all([load(botId, current), updateStatus.load()]);
    if (generation === current && props.botId === botId) setBusy(false);
  }
  return { updates, unverified, busy, message, error, check, resolve, updateStatus };
}

function StatusDisplay(props: { status: UpdateStatus }) {
  return <section aria-label="Update status">
    <h4 style={{ margin: ".25rem 0" }}>Update status</h4>
    <dl class="placement">
      <div><dt>Inbox total</dt><dd>{props.status.inbox.total}</dd></div>
      <div><dt>Queued</dt><dd>{props.status.inbox.queued}</dd></div>
      <div><dt>Leased</dt><dd>{props.status.inbox.leased}</dd></div>
      <div><dt>Uncertain</dt><dd>{props.status.inbox.uncertain}</dd></div>
      <Show when={props.status.inbox.unverifiedReceipts !== undefined}>
        <div><dt>Unverified legacy completions</dt><dd>{props.status.inbox.unverifiedReceipts}</dd></div>
      </Show>
      <Show when={props.status.inbox.legacyFallbacks !== undefined}>
        <div><dt>Opaque legacy completions</dt><dd>{props.status.inbox.legacyFallbacks}</dd></div>
      </Show>
      <div><dt>Observed worker state</dt><dd>{props.status.worker.state.replaceAll("_", " ")}</dd></div>
      <div><dt>Worker observation time</dt><dd>
        <Show when={props.status.worker.updatedAt != null} fallback="Not available">
          {new Date(props.status.worker.updatedAt! * 1000).toLocaleString()}
        </Show>
      </dd></div>
    </dl>
    <p>Counts and the update list are separate snapshots and may differ. Worker state is an observation and may become stale; unknown means no current observation is available.</p>
    <Show when={(props.status.inbox.legacyFallbacks ?? 0) > 0}>
      <p>These legacy completion markers cannot be matched safely to an update ID. They are preserved for review.</p>
    </Show>
  </section>;
}

function LegacyReceipts(props: { items: UnverifiedReceipt[] }) {
  return <section aria-label="Unverified legacy completions">
    <h4>Unverified legacy completions</h4>
    <p>These older completion records have no stored payload. Check uncertain updates if a matching update is delivered again.</p>
    <ul class="listing"><For each={props.items}>{(item) => <li>
      <span class="mono">{item.updateId}</span>{" · "}
      <time dateTime={new Date(item.completedAt * 1000).toISOString()}>{new Date(item.completedAt * 1000).toLocaleString()}</time>
    </li>}</For></ul>
  </section>;
}

export function UpdateControls(props: { botId: string; state: string }) {
  const controls = createUpdateState(props);
  return <section aria-labelledby="uncertain-updates-title" style={{ padding: "1rem", display: "grid", gap: ".75rem" }}>
    <h3 id="uncertain-updates-title" style={{ margin: "0" }}>Uncertain Telegram updates</h3>
    <p>These updates may have already had effects, but their outcomes are unknown. Retrying can repeat those effects.</p>
    <div><button type="button" disabled={controls.busy()} onClick={() => void controls.check()}>
      {controls.busy() ? "Working…" : "Check updates and status"}
    </button></div>
    <Show when={controls.updateStatus.error()}><p role="status">{controls.updateStatus.error()}</p></Show>
    <Show when={controls.updateStatus.status()}>{(status) => <StatusDisplay status={status()} />}</Show>
    <Show when={props.state !== "stopped"}><p>Stop the bot before resolving an update. Current displayed state: {props.state}.</p></Show>
    <Show when={controls.message()}><p role="status">{controls.message()}</p></Show>
    <Show when={controls.error()}><p class="error" role="alert">{controls.error()}</p></Show>
    <Show when={controls.updates()}>{(items) => <>
      <Show when={items().length > 0} fallback={<p>No uncertain updates found.</p>}>
        <p>Showing up to 100 updates. Acknowledge marks an update complete without running it again.</p>
        <ul class="listing">
          <For each={items()}>{(item) => <li style={{ padding: ".75rem 0", display: "grid", gap: ".5rem" }}>
            <div>Update ID: <span class="mono">{item.updateId}</span></div>
            <Show when={item.legacyRedelivery}>
              <p>A legacy completion was redelivered without its original payload. Review prior activity before choosing an action.</p>
            </Show>
            <p>{item.legacyRedelivery ? "Redelivery received" : "Started"}: <time dateTime={new Date(item.startedAt * 1000).toISOString()}>
              {new Date(item.startedAt * 1000).toLocaleString()}
            </time></p>
            <div style={{ display: "flex", "flex-wrap": "wrap", gap: ".5rem" }}>
              <button type="button" aria-label={`Retry update ${item.updateId}`} disabled={controls.busy() || props.state !== "stopped"} onClick={() => void controls.resolve(item.updateId, "retry")}>Retry</button>
              <button type="button" aria-label={`Acknowledge update ${item.updateId}`} disabled={controls.busy() || props.state !== "stopped"} onClick={() => void controls.resolve(item.updateId, "acknowledge")}>Acknowledge</button>
            </div>
          </li>}</For>
        </ul>
      </Show>
    </>}</Show>
    <Show when={controls.unverified()?.length}><LegacyReceipts items={controls.unverified()!} /></Show>
    <Show when={(controls.updateStatus.status()?.inbox.unverifiedReceipts ?? 0) > (controls.unverified()?.length ?? 0)}>
      <p>The 100-item list prioritizes uncertain updates; additional legacy completions may not be shown.</p>
    </Show>
  </section>;
}
