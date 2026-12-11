import { createSignal, For, onCleanup, onMount, Show } from "solid-js";
import { currentSession } from "./api";
import { getGitChanges, type GitChange, type GitChanges } from "./git-changes-api";
import { Icon } from "./icon";

const labels: Record<string, string> = { A: "Added", M: "Modified", D: "Deleted", R: "Renamed", C: "Copied", T: "Type changed", U: "Conflict" };
const conflicts = new Set(["DD", "AU", "UD", "UA", "DU", "AA", "UU"]);

function describe(change: GitChange) {
  const pair = change.index + change.worktree;
  if (pair === "??") return "Untracked";
  if (conflicts.has(pair)) return "Conflict";
  return [change.index !== " " && `Staged: ${labels[change.index]}`,
    change.worktree !== " " && labels[change.worktree]].filter(Boolean).join(" · ");
}

export function GitChangesView(props: { botId: string; onExpired: () => void }) {
  const [data, setData] = createSignal<GitChanges>();
  const [busy, setBusy] = createSignal(false);
  const [error, setError] = createSignal("");
  let controller: AbortController | undefined;
  let generation = 0;
  onCleanup(() => { generation += 1; controller?.abort(); });
  async function load() {
    const bot = props.botId, current = ++generation;
    controller?.abort(); controller = new AbortController();
    setBusy(true); setError("");
    const result = await getGitChanges(bot, controller.signal);
    if (generation !== current || props.botId !== bot) return;
    setBusy(false);
    if (!result.ok) {
      const session = currentSession();
      if (result.status === 401 && (!session || session.botId !== bot || session.expiresAt <= Date.now())) props.onExpired();
      setData(undefined); setError("Git changes are unavailable on this zone. Try again later.");
      return;
    }
    setData(result.data);
  }
  onMount(() => void load());
  return <>
    <div class="git-changes-heading"><p>File edits are live. Untracked files ignored by Git are not shown.</p>
      <button class="explorer-action-button" type="button" aria-label="Refresh changes" title="Refresh changes"
        disabled={busy()} onClick={() => void load()}><Icon name="refresh" /></button></div>
    <Show when={error()}><p class="error" role="alert">{error()}</p></Show>
    <Show when={busy()}><p role="status">Loading changes…</p></Show>
    <Show when={data()}>{(status) => <>
      <Show when={status().state === "not_repository"}><p>This bot does not have a Git repository.</p></Show>
      <Show when={status().state === "ready" && status().changes.length === 0}><p>No tracked or untracked changes.</p></Show>
      <ul class="listing git-history-list git-changes-list"><For each={status().changes}>{(change) => <li>
        <strong>{change.path}</strong><span>{describe(change)}</span>
      </li>}</For></ul>
      <Show when={status().truncated}><p>More changes exist; this list is limited.</p></Show>
    </>}</Show>
  </>;
}
