import { createEffect, createMemo, createSignal, For, lazy, on, onCleanup, Show, Suspense } from "solid-js";
import { createRead, Explorer, ExplorerEmpty, ReadResult } from "./explorer";
import { FileEditor } from "./file-editor";
import { FileActions } from "./file-actions";
import { GitHistory } from "./git-history";
import { Icon } from "./icon";
import { guardPendingEdits, Link, navigate, workspaceUrl } from "./navigation";

const CodeEditor = lazy(() => import("./code-editor"));

type FileEntry = { path: string; directory?: boolean; bytes?: number | null };
type FileList = { entries: FileEntry[]; writable?: boolean };
type Preview = FileEntry & { text: string | null; editable?: boolean; editingUnavailable?: boolean };
type Replacement = { id: number; botId: string; path: string; text: string };
type Folder = { name: string; path: string; folders: Map<string, Folder>; files: FileEntry[] };

function fileTree(entries: FileEntry[]) {
  const root: Folder = { path: "", name: "", folders: new Map(), files: [] };
  for (const entry of entries) {
    let parent = root;
    const parts = entry.path.replace(/\/$/, "").split("/");
    for (const part of entry.directory ? parts : parts.slice(0, -1)) {
      let folder = parent.folders.get(part);
      if (!folder) {
        folder = { name: part, path: parent.path + part + "/", folders: new Map(), files: [] };
        parent.folders.set(part, folder);
      }
      parent = folder;
    }
    if (!entry.directory) parent.files.push(entry);
  }
  return root;
}

function directorySizes(entries: FileEntry[]) {
  const totals = new Map<string, number | null>();
  for (const file of entries) {
    if (file.directory) continue;
    let path = "";
    for (const part of file.path.split("/").slice(0, -1)) {
      path += part + "/";
      const total = totals.get(path);
      totals.set(path, total === null || file.bytes == null ? null : (total ?? 0) + file.bytes);
    }
  }
  return totals;
}

function Size(props: { bytes?: number | null }) {
  return <Show when={props.bytes != null}>
    <span class="explorer-meta" title={`${props.bytes} bytes`}>{formatSize(props.bytes ?? 0)}</span>
  </Show>;
}

function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / 1024 ** 2).toFixed(1)} MiB`;
}

type BranchProps = {
  folder: Folder;
  sizes: Map<string, number | null>;
  active: string | null;
  botId: string;
  open: (path: string) => boolean;
  toggle: (path: string) => void;
  directory: string | null;
  selectDirectory: (path: string | null) => void;
};

function Branch(props: BranchProps) {
  return <ul class="explorer-items">
    <For each={[...props.folder.folders.values()].sort((a, b) => a.name.localeCompare(b.name))}>
      {(folder) => <li>
        <div class="folder-row" classList={{ "folder-selected": props.directory === folder.path }}>
          <button class="folder-expand" type="button" aria-expanded={props.open(folder.path)}
            aria-label={`${props.open(folder.path) ? "Collapse" : "Expand"} folder ${folder.path}`}
            onClick={() => props.toggle(folder.path)}><Icon name="chevron" /></button>
          <button class="folder-toggle" type="button" aria-current={props.directory === folder.path ? "true" : undefined}
            title={`Select folder ${folder.path} for file actions`} onClick={() => props.selectDirectory(folder.path)}>
            <Icon name="files" /><span>{folder.name}</span><Size bytes={props.sizes.get(folder.path)} />
          </button>
        </div>
        <Show when={props.open(folder.path)}><Branch {...props} folder={folder} /></Show>
      </li>}
    </For>
    <For each={props.folder.files}>{(entry) => <li onClick={() => props.selectDirectory(null)}>
      <Link href={workspaceUrl("files", props.botId, { path: entry.path })} current={props.active === entry.path}>
        <Icon name="file" /><span class="mono" title={entry.path}>{entry.path.split("/").at(-1)}</span><Size bytes={entry.bytes} />
      </Link>
    </li>}</For>
  </ul>;
}

function FileTree(props: { entries: FileEntry[]; path: string | null; botId: string; search: string;
  directory: string | null; selectDirectory: (path: string | null) => void }) {
  const [expanded, setExpanded] = createSignal(new Map<string, boolean>());
  const query = () => props.search.trim().toLowerCase();
  const [filteredExpansion, setFilteredExpansion] = createSignal(new Map<string, boolean>());
  createEffect(() => {
    query();
    setFilteredExpansion(new Map());
  });
  createEffect(() => {
    const parts = props.path?.split("/").slice(0, -1) ?? [];
    if (!parts.length) return;
    setExpanded((previous) => {
      const next = new Map(previous);
      let prefix = "";
      for (const part of parts) {
        prefix += part + "/";
        next.set(prefix, true);
      }
      return next;
    });
  });
  const sizes = createMemo(() => directorySizes(props.entries));
  const tree = createMemo(() => fileTree(props.entries.filter((entry) => entry.path.toLowerCase().includes(query()))));
  const open = (path: string) => query() ? filteredExpansion().get(path) ?? true : expanded().get(path) ?? false;
  const toggle = (path: string) => {
    const set = query() ? setFilteredExpansion : setExpanded;
    set((previous) => new Map(previous).set(path, !open(path)));
  };
  return <Show when={tree().folders.size || tree().files.length}
    fallback={<p class="empty">{query() ? "No matching files." : "No files available."}</p>}>
    <Branch sizes={sizes()} folder={tree()} active={props.directory ? null : props.path} botId={props.botId} open={open} toggle={toggle}
      directory={props.directory} selectDirectory={props.selectDirectory} />
  </Show>;
}

function FilePreview(props: { botId: string; data: Preview; onSaved: () => void; onBusyOrDirty: (value: boolean) => void;
  replacement?: Replacement; onReplacementApplied: (id: number) => void }) {
  return <Show when={props.data.editable} fallback={<>
    <div class="panel-head"><Icon name="file" /><h2 title={props.data.path}>{props.data.path}</h2></div>
      <Show when={props.data.editingUnavailable}><p class="empty" role="status">Editing is temporarily unavailable. You can still view your files.</p></Show>
      <Show when={props.data.text} fallback={<p class="empty">{props.data.text === null
        ? "Text preview is unavailable for binary files or files larger than 1 MiB." : "This file is empty."}</p>}>
        <Suspense fallback={<p class="empty" role="status">Loading preview…</p>}>
          <CodeEditor path={props.data.path} text={props.data.text ?? ""} readOnly />
        </Suspense>
      </Show>
    </>}>
      <FileEditor botId={props.botId} path={props.data.path} text={props.data.text ?? ""} onSaved={props.onSaved} onBusyOrDirty={props.onBusyOrDirty}
        replacement={props.replacement?.botId === props.botId && props.replacement.path === props.data.path ? props.replacement : undefined}
        onReplacementApplied={props.onReplacementApplied} />
  </Show>;
}

function createHistoryReplacement(props: { botId: string; path: string | null }, preview: ReturnType<typeof createRead<Preview>>,
  writable: () => boolean | undefined, busy: () => boolean) {
  const [replacement, setReplacement] = createSignal<Replacement>();
  let replacementId = 0;
  createEffect(on(() => [props.botId, props.path], () => setReplacement(undefined), { defer: true }));
  const canLoad = () => {
    const result = preview.result();
    return !!props.path && writable() === true && !busy() && !preview.result.loading
      && !!result?.ok && result.data.path === props.path && result.data.editable === true;
  };
  function load(path: string, text: string) {
    if (!canLoad() || path !== props.path) return false;
    setReplacement({ id: ++replacementId, botId: props.botId, path, text });
    return true;
  }
  return { replacement, canLoad, load, applied: (id: number) => setReplacement((current) => current?.id === id ? undefined : current) };
}

export function Files(props: { botId: string; path: string | null; onExpired: () => void }) {
  const [search, setSearch] = createSignal("");
  const [directory, setDirectory] = createSignal<string | null>(null);
  const [busyOrDirty, setBusyOrDirty] = createSignal(false);
  onCleanup(guardPendingEdits(busyOrDirty));
  createEffect(on(() => [props.botId, props.path], () => setDirectory(null), { defer: true }));
  const list = createRead<FileList>("files", () => "", props.onExpired);
  const preview = createRead<Preview>("files", () => props.path ?? false, props.onExpired);
  const fileList = () => { const result = list.result(); return result?.ok && Array.isArray(result.data.entries) ? result.data : undefined; };
  const writable = () => fileList()?.writable;
  const history = createHistoryReplacement(props, preview, writable, busyOrDirty);
  return <Explorer title="File tree" icon="files" selection={props.path} searchLabel="Search files"
    search={search()} onSearch={setSearch} actions={<><GitHistory botId={props.botId} path={props.path} onExpired={props.onExpired}
      canLoad={history.canLoad()} onLoad={history.load} /><Show when={writable()}>
      <FileActions botId={props.botId} selected={directory() ? null : props.path} directory={directory()} openFile={props.path} busyOrDirty={busyOrDirty()}
        refresh={list.retry} onChanged={(action, path, destination) => {
          if (action === "delete_directory" && directory()?.replace(/\/$/, "") === path) setDirectory(null);
          if (action === "move_directory") {
            if (directory()?.replace(/\/$/, "") === path) setDirectory(destination + "/");
            if (props.path?.startsWith(path + "/")) navigate(workspaceUrl("files", props.botId, { path: destination + props.path.slice(path.length) }));
            return;
          }
          if (path !== props.path || !["move", "delete_file"].includes(action)) return;
          navigate(workspaceUrl("files", props.botId, action === "move" ? { path: destination } : undefined));
        }} />
    </Show></>} sidebar={
      <Show when={fileList()} fallback={<ReadResult read={list} label="files" valid={(data) => Array.isArray(data.entries)}>
        {(data) => <FileTree entries={data.entries} path={props.path} botId={props.botId} search={search()}
          directory={directory()} selectDirectory={setDirectory} />}
      </ReadResult>}>
        {(data) => <FileTree entries={data().entries} path={props.path} botId={props.botId} search={search()}
          directory={directory()} selectDirectory={setDirectory} />}
      </Show>
    }>
    <Show when={props.path !== null} fallback={
      <ExplorerEmpty icon="file" title="Select a file" detail="Choose a file from the tree to view its contents." />
    }>
      <ReadResult read={preview} label="file" valid={(data) => data.text === null || typeof data.text === "string"}>
        {(data) => <FilePreview botId={props.botId} data={data} onSaved={list.retry} onBusyOrDirty={setBusyOrDirty} replacement={history.replacement()}
          onReplacementApplied={history.applied} />}
      </ReadResult>
    </Show>
  </Explorer>;
}
