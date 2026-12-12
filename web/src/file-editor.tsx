import { createEffect, createSignal, lazy, onCleanup, Show, Suspense } from "solid-js";
import { Icon } from "./icon";
import { saveSnapshotFile } from "./api";
import { SaveToast } from "./save-toast";

const CodeEditor = lazy(() => import("./code-editor"));

function acceptReplacement(id: number, applied: (id: number) => void, busy: boolean, reject: () => void) {
  applied(id);
  if (!busy) return true;
  reject();
  return false;
}

export function FileEditor(props: { botId: string; path: string; text: string; onSaved: () => void; onBusyOrDirty: (value: boolean) => void;
  replacement?: { id: number; text: string }; onReplacementApplied: (id: number) => void }) {
  const editorBotId = props.botId;
  const [saved, setSaved] = createSignal(props.text);
  const [text, setText] = createSignal(props.text);
  const [pending, setPending] = createSignal(false);
  const [message, setMessage] = createSignal("");
  const [toast, setToast] = createSignal(0);
  createEffect(() => props.onBusyOrDirty(pending() || saved() !== text()));
  onCleanup(() => props.onBusyOrDirty(false));
  async function save(event?: SubmitEvent) {
    event?.preventDefault();
    if (pending() || saved() === text()) return;
    const next = text();
    if (new TextEncoder().encode(next).length > 1048576) {
      setMessage("This file exceeds the 1 MiB editing limit.");
      return;
    }
    setPending(true);
    const result = await saveSnapshotFile(editorBotId, props.path, saved(), next);
    setPending(false);
    if (result.ok) {
      setSaved(next);
      props.onSaved();
      setMessage(""); setToast((value) => value + 1);
    } else {
      setMessage(result.error === "session_moved_retry" ? "Your bot moved to another zone. Your edits are still here; save again."
        : result.status === 409 ? "This file changed in another session. Copy your edits before reopening it."
        : result.status === 423 ? "Another file operation is running for this bot. Your edits are still here; try again shortly."
        : result.status === 401 ? "Your session expired. Copy your edits before signing in again."
          : result.status === 403 ? "The server could not save this file with its current permissions or ownership. Your edits are still here."
          : "The save could not be confirmed. Your edits are still here; reload the file to check its current contents.");
    }
  }

  return <form class="file-editor" onSubmit={save}>
    <div class="panel-head editor-heading">
      <Icon name="file" /><h2 title={props.path}>{props.path}</h2>
      <button type="submit" class="primary" disabled={pending() || saved() === text()}>{pending() ? "Saving…" : "Save"}</button>
    </div>
    <Suspense fallback={<div class="editor-status" role="status">Loading editor…</div>}>
      <CodeEditor path={props.path} text={props.text} onChange={setText} onSave={() => void save()} readOnly={pending()}
        replacement={props.replacement} acceptReplacement={(id) => acceptReplacement(id, props.onReplacementApplied,
          pending() || saved() !== text(), () => setMessage("The editor changed before the historical text could be loaded. Your edits are still here."))} />
    </Suspense>
    <Show when={message()}><div class="editor-status" role="alert">{message()}</div></Show>
    <Show when={toast()} keyed>{(_value: number) => <SaveToast close={() => setToast(0)} />}</Show>
  </form>;
}
