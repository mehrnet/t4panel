import { createSignal, Show } from "solid-js";
import { previewRouter } from "./api";

export function RouterPreview(props: { botId: string }) {
  const [paths, setPaths] = createSignal("");
  const [result, setResult] = createSignal("");
  const [busy, setBusy] = createSignal(false);
  async function preview(event: SubmitEvent) {
    event.preventDefault(); setBusy(true); setResult("");
    const response = await previewRouter(props.botId, paths().split("\n").map((line) => line.trim()).filter(Boolean));
    setBusy(false);
    setResult(response.ok ? `Preview only; nothing has been applied.\n${response.data.blockedMatchers.join("\n")}`
      : "Could not validate rules. Use one absolute path per line, with letters, numbers, dots, dashes and underscores.");
  }
  return <section class="panel router-preview">
    <div class="panel-head"><h2>Public route rules</h2></div>
    <form onSubmit={preview}>
      <label for="router-paths">Blocked paths, one per line</label>
      <textarea id="router-paths" value={paths()} onInput={(event) => setPaths(event.currentTarget.value)} />
      <button type="submit" disabled={busy()}>{busy() ? "Checking…" : "Preview rules"}</button>
      <p>Preview only. Saving and applying route changes is not available yet.</p>
      <Show when={result()}><pre role="status">{result()}</pre></Show>
    </form>
  </section>;
}
