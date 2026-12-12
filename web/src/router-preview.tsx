import { createEffect, createResource, createSignal, Show } from "solid-js";
import { previewRouter } from "./api";
import { getRouterPolicy, saveRouterPolicy } from "./router-api";

export function RouterPreview(props: { botId: string }) {
  const [paths, setPaths] = createSignal("");
  const [result, setResult] = createSignal("");
  const [revision, setRevision] = createSignal("");
  const [policyStatus, setPolicyStatus] = createSignal("Loading saved policy…");
  const [busy, setBusy] = createSignal(false);
  const [savedPolicy] = createResource(() => props.botId, getRouterPolicy);
  createEffect(() => {
    const response = savedPolicy();
    if (!response) return;
    if (!response.ok) {
      setRevision("");
      setPolicyStatus("Persistent route rules are not configured on this zone.");
      return;
    }
    setPaths(response.data.blocked_paths.join("\n"));
    setRevision(response.data.revision);
    setPolicyStatus(response.data.applied ? "Policy is active." : "Saved policy is waiting for router apply.");
  });
  async function preview() {
    setBusy(true); setResult("");
    const response = await previewRouter(props.botId, paths().split("\n").map((line) => line.trim()).filter(Boolean));
    setBusy(false);
    setResult(response.ok ? `Preview only; nothing has been applied.\n${response.data.blockedMatchers.join("\n")}`
      : "Could not validate rules. Use one absolute path per line, with letters, numbers, dots, dashes and underscores.");
  }
  async function save() {
    if (!revision()) return;
    setBusy(true); setResult("");
    const response = await saveRouterPolicy(props.botId, revision(),
      paths().split("\n").map((line) => line.trim()).filter(Boolean));
    setBusy(false);
    if (!response.ok) {
      setResult(response.error === "session_moved_retry" ? "Your bot moved to another zone. Try saving again."
        : response.status === 0 || response.status >= 500 ? "The save could not be confirmed. Reload the policy before retrying."
        : response.status === 409 ? "This policy changed elsewhere. Reload the workspace before saving." : "Could not save route policy.");
      return;
    }
    setRevision(response.data.revision);
    setPolicyStatus(response.data.applied ? "Policy is active." : "Saved policy is waiting for router apply; public routing is unchanged.");
    setResult("Policy saved.");
  }
  return <RouterPolicyForm
    paths={paths} setPaths={setPaths} result={result} policyStatus={policyStatus}
    busy={busy} canSave={() => Boolean(revision())} onPreview={preview} onSave={save}
  />;
}

type RouterPolicyFormProps = {
  paths: () => string;
  setPaths: (value: string) => void;
  result: () => string;
  policyStatus: () => string;
  busy: () => boolean;
  canSave: () => boolean;
  onPreview: () => void;
  onSave: () => void;
};

function RouterPolicyForm(props: RouterPolicyFormProps) {
  return <section class="panel router-preview">
    <div class="panel-head"><h2>Public route rules</h2></div>
    <form onSubmit={(event) => event.preventDefault()}>
      <label for="router-paths">Blocked paths, one per line</label>
      <textarea id="router-paths" value={props.paths()} onInput={(event) => props.setPaths(event.currentTarget.value)} />
      <div class="router-actions">
        <button type="button" disabled={props.busy()} onClick={props.onPreview}>
          {props.busy() ? "Working…" : "Preview rules"}
        </button>
        <button type="button" disabled={props.busy() || !props.canSave()} onClick={props.onSave}>Save policy</button>
      </div>
      <p>{props.policyStatus()}</p>
      <Show when={props.result()}><pre role="status">{props.result()}</pre></Show>
    </form>
  </section>;
}
