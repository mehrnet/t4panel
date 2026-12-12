import { createSignal, onCleanup, onMount, Show } from "solid-js";
import { currentSession } from "./api";
import { getGitPreview, type GitPreview } from "./git-preview-api";

export function GitFilePreview(props: { botId: string; path: string; commit: string; onExpired: () => void; onBack: () => void;
  canLoad: boolean; onLoad: (text: string) => boolean }) {
  const [data, setData] = createSignal<GitPreview>();
  const [error, setError] = createSignal("");
  const [copied, setCopied] = createSignal(false);
  const controller = new AbortController();
  onCleanup(() => controller.abort());
  onMount(async () => {
    const result = await getGitPreview(props.botId, props.commit, props.path, controller.signal);
    if (controller.signal.aborted) return;
    if (!result.ok) {
      const session = currentSession();
      if (result.status === 401 && (!session || session.botId !== props.botId || session.expiresAt <= Date.now())) props.onExpired();
      setError("This file is unavailable in the selected commit or this zone does not support preview.");
    } else setData(result.data);
  });
  async function copy() {
    const value = data();
    if (value?.state !== "ready") return;
    try { await navigator.clipboard.writeText(value.text); setCopied(true); }
    catch { setError("Copy failed. Select the text to copy it instead."); }
  }
  function load() {
    const value = data();
    if (value?.state === "ready" && props.canLoad) props.onLoad(value.text);
  }
  return <section class="git-preview">
    <div class="git-preview-heading"><button type="button" onClick={props.onBack}>Back to history</button>
      <Show when={data()?.state === "ready"}><div class="git-preview-actions">
        <button type="button" onClick={() => void copy()}>{copied() ? "Copied" : "Copy text"}</button>
        <button type="button" disabled={!props.canLoad} onClick={load}
          title={props.canLoad ? "Load into the editor without saving" : "Finish current edits before loading"}>Load into editor</button>
      </div></Show>
    </div>
    <p>Preview of <strong>{props.path}</strong> at <span class="mono">{props.commit.slice(0, 12)}</span>. The live file is unchanged.</p>
    <Show when={error()}><p class="error" role="alert">{error()}</p></Show>
    <Show when={data()} fallback={<Show when={!error()}><p role="status">Loading preview…</p></Show>}>
      {(value) => <>
        <Show when={value().state === "binary"}><p>Binary files cannot be previewed as text.</p></Show>
        <Show when={value().state === "too_large"}><p>This file is larger than the 64 KiB preview limit.</p></Show>
        <Show when={value().state === "ready"}><pre class="git-preview-content">{(value() as { state: "ready"; text: string }).text}</pre></Show>
      </>}
    </Show>
  </section>;
}
