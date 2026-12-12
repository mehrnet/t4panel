import { createSignal, Show } from "solid-js";
import { downloadFile, fileAction } from "./api";
import { Icon } from "./icon";

type ActionProps = { botId: string; selected: string | null; directory: string | null; busyOrDirty: boolean;
  openFile: string | null;
  refresh: () => void; onChanged: (action: string, path: string, destination: string) => void };
type ActionState = ReturnType<typeof createActionState>;

function initialPath(action: string, selected: string | null, directory: string | null) {
  if (["delete_directory", "move_directory", "copy_directory"].includes(action)) return (directory ?? "").replace(/\/$/, "");
  if (!["create", "mkdir", "upload"].includes(action)) return selected ?? "";
  return directory ?? (selected?.includes("/") ? selected.slice(0, selected.lastIndexOf("/") + 1) : "");
}

function createActionState(props: ActionProps) {
  const [operation, setOperation] = createSignal("create");
  const [path, setPath] = createSignal("");
  const [destination, setDestination] = createSignal("");
  const [file, setFile] = createSignal<File>();
  const [message, setMessage] = createSignal("");
  const [busy, setBusy] = createSignal(false);
  function choose(action: string) {
    setOperation(action); setMessage(""); setDestination(""); setFile(undefined);
    setPath(initialPath(action, props.selected, props.directory));
  }
  async function submit(event: SubmitEvent) {
    event.preventDefault();
    const action = operation();
    if (props.busyOrDirty && ((["move", "delete_file"].includes(action) && path() === props.openFile)
      || (["move_directory", "delete_directory"].includes(action) && props.openFile?.startsWith(path() + "/")))) {
      setMessage("Save your changes and wait for saving to finish before moving or deleting the open file."); return;
    }
    if (action.startsWith("delete_") && !window.confirm(`Delete ${path()}?`)) return;
    if (action === "download") {
      setBusy(true); setMessage("");
      const result = await downloadFile(props.botId, path()); setBusy(false);
      if (!result.ok) { setMessage(result.status === 413 ? "File exceeds the 10 MiB download limit." : "Could not download this file."); return; }
      const url = URL.createObjectURL(result.data); const link = document.createElement("a");
      link.href = url; link.download = path().split("/").at(-1) || "download"; link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000); setMessage("Download started."); return;
    }
    const upload = file();
    if (action === "upload" && (!upload || upload.size > 10 * 1024 * 1024)) {
      setMessage("Select a file no larger than 10 MiB."); return;
    }
    setBusy(true); setMessage("");
    try {
      const data = action === "upload" && upload ? await readUpload(upload) : undefined;
      const result = await fileAction(props.botId, { action, path: path(),
        ...(["move", "copy", "move_directory", "copy_directory"].includes(action) ? { destination: destination() } : {}),
        ...(data !== undefined ? { data } : {}) });
      if (!result.ok) {
        setMessage(result.error === "session_moved_retry" ? "Your bot moved to another zone. Try the operation again."
          : result.status === 0 || result.status >= 500 ? "The result could not be confirmed. Refresh and check before retrying."
          : result.status === 409 ? "Destination exists or directory is not empty."
          : result.status === 423 ? "Another file operation is running for this bot. Try again shortly."
          : result.status === 403 ? "Access denied. Check the file or folder's ownership and permissions."
            : "Operation failed. Check the path and permissions.");
      } else { setMessage("Operation completed."); props.onChanged(action, path(), destination()); props.refresh(); }
    } catch { setMessage(action === "upload" ? "Could not read upload or complete the operation." : "Operation failed. Check the path and permissions."); }
    finally { setBusy(false); }
  }
  return { operation, path, setPath, destination, setDestination, setFile, message, busy, choose, submit };
}

function readUpload(file: File) {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1] ?? "");
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

function ActionForm(props: { state: ActionState; close: () => void; selected: string | null; directory: string | null }) {
  const s = props.state;
  return <form class="file-action-form" onSubmit={s.submit}>
    <div class="file-action-heading"><div><h2 id="file-action-title">File actions</h2>
      <p><Show when={props.directory} fallback={<Show when={props.selected} fallback={<>No item selected · bot root</>}>
        File target: <span class="mono">{props.selected}</span></Show>}>
        Folder target: <span class="mono">{props.directory}</span></Show></p></div>
      <button type="button" class="file-action-close" aria-label="Close file actions" disabled={s.busy()} onClick={props.close}>×</button>
    </div>
    <div class="file-action-fields">
      <label>Operation<select autofocus value={s.operation()} onChange={(event) => s.choose(event.currentTarget.value)}>
        <option value="create">New file</option><option value="mkdir">New folder</option><option value="upload">Upload file</option>
        <Show when={props.selected}><option value="download">Download file</option><option value="copy">Copy file</option>
          <option value="move">Move or rename file</option><option value="delete_file">Delete file</option></Show>
        <Show when={props.directory}><option value="copy_directory">Copy folder</option><option value="move_directory">Move or rename folder</option>
          <option value="delete_directory">Delete empty folder</option></Show>
      </select></label>
      <label>Path<input placeholder="e.g. folder/file.txt" required pattern=".*[^/]" title="Enter a complete path without a trailing slash."
        readOnly={!['create', 'mkdir', 'upload'].includes(s.operation())}
        value={s.path()}
        onInput={(event) => s.setPath(event.currentTarget.value)} /></label>
      <p class="file-action-hint">Paths are relative to the bot root. For new items, include a name.</p>
      <Show when={["copy", "move", "move_directory", "copy_directory"].includes(s.operation())}>
        <label>Destination<input placeholder="e.g. folder/new-name.txt" required value={s.destination()}
          onInput={(event) => s.setDestination(event.currentTarget.value)} /></label>
      </Show>
      <Show when={s.operation() === "copy_directory"}>
        <p class="file-action-hint">Up to 50 MiB and 10,000 entries. Symbolic links and hard-linked files are not supported.</p>
      </Show>
      <Show when={s.operation() === "copy"}>
        <p class="file-action-hint">Maximum file size: 10 MiB. File permissions are preserved.</p>
      </Show>
      <Show when={s.operation() === "upload"}><label>File to upload<input type="file" required
        onChange={(event) => { const file = event.currentTarget.files?.[0]; s.setFile(file);
          if (file && (!s.path() || s.path().endsWith("/"))) s.setPath(s.path() + file.name); }} /></label>
        <p class="file-action-hint">Maximum file size: 10 MiB.</p></Show>
      <Show when={s.message()}><p class="file-action-message" role="status">{s.message()}</p></Show>
    </div>
    <div class="file-action-footer"><button type="button" disabled={s.busy()} onClick={props.close}>Cancel</button>
      <button class="primary" type="submit" disabled={s.busy()}>{s.busy() ? "Working…" : "Apply action"}</button></div>
  </form>;
}

export function FileActions(props: ActionProps) {
  const state = createActionState(props);
  let dialog!: HTMLDialogElement;
  let trigger!: HTMLButtonElement;
  function open() { state.choose("create"); dialog.showModal(); }
  function close() { if (!state.busy()) dialog.close(); }
  return <>
    <button class="explorer-action-button" type="button" ref={trigger} aria-label="File actions" title="File actions"
      aria-haspopup="dialog" onClick={open}><Icon name="more" /></button>
    <dialog class="file-action-dialog" ref={dialog} aria-labelledby="file-action-title"
      onCancel={(event) => { if (state.busy()) event.preventDefault(); }} onClose={() => trigger.focus()}>
      <ActionForm state={state} close={close} selected={props.selected} directory={props.directory} />
    </dialog>
  </>;
}
