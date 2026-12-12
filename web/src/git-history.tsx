import { createEffect, createSignal, For, on, onCleanup, Show } from "solid-js";
import { currentSession } from "./api";
import { getGitHistory, type History } from "./git-history-api";
import { GitChangesView } from "./git-changes";
import { GitFilePreview } from "./git-preview";
import { Icon } from "./icon";

function createHistoryState(props: { botId: string; onExpired: () => void }) {
  const [data, setData] = createSignal<History>();
  const [busy, setBusy] = createSignal(false);
  const [error, setError] = createSignal("");
  let controller: AbortController | undefined;
  let generation = 0;
  function reset() { generation += 1; controller?.abort(); setBusy(false); setData(undefined); setError(""); }
  onCleanup(reset);

  async function load(next: string | null) {
    if (busy()) return;
    const bot = props.botId, current = ++generation;
    controller?.abort(); controller = new AbortController();
    setBusy(true); setError("");
    const result = await getGitHistory(bot, next, controller.signal);
    if (generation !== current || props.botId !== bot) return;
    setBusy(false);
    if (!result.ok) {
      const session = currentSession();
      if (result.status === 401 && (!session || session.botId !== bot || session.expiresAt <= Date.now())) props.onExpired();
      setError("Git history is unavailable on this zone. Try again later.");
      return;
    }
    setData((previous) => next && previous && result.data.state === "ready"
      ? { ...result.data, commits: [...previous.commits, ...result.data.commits] } : result.data);
  }
  return { data, busy, error, reset, load };
}

function HistoryContents(props: { history: History; busy: boolean; path: string | null;
  load: (cursor: string | null) => Promise<void>; preview: (commit: string) => void }) {
  return <>
    <Show when={props.history.state === "not_repository"}><p>This bot does not have a Git repository.</p></Show>
    <Show when={props.history.state === "no_head"}><p>No HEAD commit is available in this repository.</p></Show>
    <Show when={props.history.state === "ready" && props.history.commits.length === 0}><p>No commits found.</p></Show>
    <ul class="listing git-history-list"><For each={props.history.commits}>{(commit) => <li>
      <strong>{commit.subject || "(no subject)"}</strong>
      <span class="mono">{commit.id.slice(0, 12)}</span>{" · "}<span>{commit.author}</span>{" · "}
      <time dateTime={new Date(commit.committedAt * 1000).toISOString()}>{new Date(commit.committedAt * 1000).toLocaleString()}</time>
      <button class="git-preview-button" type="button" disabled={!props.path}
        title={props.path ? `Preview ${props.path}` : "Select a file first"} onClick={() => props.preview(commit.id)}>Preview selected file</button>
    </li>}</For></ul>
    <Show when={props.history.nextCursor}><button type="button" disabled={props.busy}
      onClick={() => void props.load(props.history.nextCursor)}>Load more</button></Show>
    <Show when={props.history.truncated}><p>History is limited to 100,050 commits.</p></Show>
  </>;
}

function GitHistoryDialog(props: { botId: string; path: string | null; onExpired: () => void;
  canLoad: boolean; onLoad: (path: string, text: string) => boolean }) {
  const state = createHistoryState(props);
  const [view, setView] = createSignal<"history" | "changes" | "preview">("history");
  const [preview, setPreview] = createSignal<{ commit: string; path: string }>();
  let dialog!: HTMLDialogElement;
  let trigger!: HTMLButtonElement;
  createEffect(on(() => props.botId, () => { state.reset(); setView("history"); dialog?.close(); }, { defer: true }));
  function open() { state.reset(); setView("history"); dialog.showModal(); void state.load(null); }
  return <>
    <button class="explorer-action-button" type="button" ref={trigger} aria-label="Git history" title="Git history"
      aria-haspopup="dialog" onClick={open}><Icon name="history" /></button>
    <dialog class="file-action-dialog git-history-dialog" ref={dialog} aria-labelledby="git-history-title"
      onClose={() => { if (!dialog.open) { state.reset(); setView("history"); trigger.focus(); } }}>
      <header class="file-action-heading"><div><h2 id="git-history-title">Git history</h2>
        <p>{view() === "history" ? "Saved commits are shown here. File edits remain live without a commit."
          : view() === "changes" ? "Review uncommitted changes." : "Review a file from a saved commit."}</p></div>
        <button type="button" class="file-action-close" aria-label="Close" onClick={() => dialog.close()}>×</button></header>
      <div class="file-action-fields">
        <div class="git-modes" role="group" aria-label="Git views">
          <button type="button" aria-pressed={view() === "history"} onClick={() => setView("history")}>History</button>
          <button type="button" aria-pressed={view() === "changes"} onClick={() => setView("changes")}>Changes</button>
        </div>
        <Show when={view() === "changes"}><GitChangesView botId={props.botId} onExpired={props.onExpired} /></Show>
        <Show when={view() === "preview" ? preview() : undefined}>{(selection) => <GitFilePreview botId={props.botId}
          path={selection().path} commit={selection().commit} onExpired={props.onExpired} onBack={() => setView("history")}
          canLoad={props.canLoad} onLoad={(text) => {
            if (!props.onLoad(selection().path, text)) return false;
            dialog.close(); return true;
          }} />}</Show>
        <Show when={view() === "history"}>
          <Show when={state.error()}><p class="error" role="alert">{state.error()}</p></Show>
          <Show when={state.data()}>{(history) => <HistoryContents history={history()} busy={state.busy()} path={props.path} load={state.load}
            preview={(commit) => { if (props.path) { setPreview({ commit, path: props.path }); setView("preview"); } }} />}</Show>
          <Show when={state.busy()}><p role="status">Loading history…</p></Show>
        </Show>
      </div>
    </dialog>
  </>;
}

export function GitHistory(props: { botId: string; path: string | null; onExpired: () => void;
  canLoad: boolean; onLoad: (path: string, text: string) => boolean }) {
  return <GitHistoryDialog botId={props.botId} path={props.path} onExpired={props.onExpired} canLoad={props.canLoad} onLoad={props.onLoad} />;
}
