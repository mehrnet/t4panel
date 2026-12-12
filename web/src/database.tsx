import { createEffect, createMemo, createSignal, For, on, onCleanup, Show } from "solid-js";
import { createRead, Explorer, PageLinks, ReadResult } from "./explorer";
import { DatabaseSchema } from "./database-schema";
import { TableLinks } from "./database-table-list";
import { readTablePage, type TablePage } from "./table-search";
import { DatabaseQuery } from "./database-query";
import { createDatabaseDelete } from "./database-delete";
import { DatabaseRecovery } from "./database-recovery";
import { confirmedCellSave, DatabaseCell, pendingCellSaves, type CellEdit } from "./database-cell";
import { trackedWriteFeatures, type trackedWriteAvailability } from "./tracked-write-availability";
import { TrackedWriteCapacity } from "./tracked-write-capacity";
import "./database.css";
import { Icon } from "./icon";
import { Link, navigate, useLocation, workspaceUrl } from "./navigation";

const pageSize = 25;
type RowPage = { editing?: { key: string; columns: string[]; nullable?: string[] } | null; columns: string[]; rows: (string | null)[][]; nextOffset: number | null; total?: number };

type FocusTarget = { row: number; column: number; scope: string };
type Selection = { rows: () => Map<string, (string | null)[]>; set: (key: string, row?: (string | null)[]) => void; clear: () => void };
type RowsProps = RowPage & { selection: Selection; botId: string; table: string; onExpired: () => void; refresh: () => void;
  focus: { target?: FocusTarget }; scope: string; tracking: ReturnType<typeof trackedWriteAvailability>;
  batchTracking: ReturnType<typeof trackedWriteAvailability> };

function rememberFocus(table: HTMLTableElement, props: RowsProps) {
  const cell = document.activeElement?.closest("td");
  const row = cell?.parentElement;
  props.focus.target = cell && row instanceof HTMLTableRowElement && table.contains(cell)
    ? { row: row.sectionRowIndex, column: cell.cellIndex, scope: props.scope } : undefined;
}

function restoreFocus(table: HTMLTableElement, props: RowsProps) {
  const target = props.focus.target;
  props.focus.target = undefined;
  if (!target || target.scope !== props.scope) return;
  queueMicrotask(() => {
    if (table.isConnected && document.activeElement === document.body) {
      table.tBodies[0]?.rows[target.row]?.cells[target.column]?.focus();
    }
  });
}

function createRowsState(props: RowsProps) {
  const [active, setActive] = createSignal("0:0");
  const [deleting, setDeleting] = createSignal(false);
  const [editingCells, setEditingCells] = createSignal(new Set<string>());
  const [stale, setStale] = createSignal(false);
  let refreshing = false;
  function trackEdit(id: string, editing: boolean) {
    setEditingCells((previous) => { const next = new Set(previous); if (editing) next.add(id); else next.delete(id); return next; });
  }
  createEffect(on(confirmedCellSave, (save) => {
    if (save?.botId === props.botId && save.table === props.table) { setStale(true); props.selection.set(save.key); }
  }, { defer: true }));
  createEffect(() => {
    if (stale() && !pendingCellSaves() && !editingCells().size && !refreshing) {
      refreshing = true; props.refresh();
    }
  });
  let operation = () => "";
  const blocked = () => deleting() || stale() || pendingCellSaves() > 0 || editingCells().size > 0 || !!operation();
  const deletion = createDatabaseDelete({
    bot: () => props.botId, table: () => props.table, columns: () => props.columns,
    selected: props.selection.rows, clear: props.selection.clear, tracking: props.batchTracking,
    blocked, deleting: setDeleting, expired: props.onExpired, refresh: props.refresh,
  });
  operation = () => deletion.operation();
  function edit(row: (string | null)[], column: string): CellEdit | undefined {
    const editing = props.editing;
    if (!editing?.columns.includes(column)) return;
    const key = row[props.columns.indexOf(editing.key)];
    if (key == null || Array.from(key).length >= 1024) return;
    return { botId: props.botId, table: props.table, column, key, nullable: !!editing.nullable?.includes(column) };
  }
  function uncertain() { props.selection.clear(); setStale(true); }
  return { active, setActive, deleting, editingCells, stale, blocked, trackEdit, edit, deletion, uncertain };
}

function Rows(props: RowsProps) {
  let table!: HTMLTableElement;
  const state = createRowsState({ ...props, refresh: () => { rememberFocus(table, props); props.refresh(); } });
  const { active, setActive, deleting, editingCells, stale, blocked, trackEdit, edit, deletion, uncertain } = state;
  const selected = props.selection.rows;
  const key = (row: (string | null)[]) => row[props.columns.indexOf(props.editing?.key ?? "")] ?? null;
  return <>
    <Show when={selected().size > 0}> <div class="database-selection" role="group" aria-label="Selected row actions">
      <span>{selected().size} row(s) selected{selected().size > 100 ? " (maximum 100)" : ""}</span><button class="database-delete-row" type="button" disabled={blocked() || selected().size > 100}
        onClick={() => void deletion.remove()}>{deleting() ? "Deleting…" : "Delete selected"}</button>
      <button type="button" disabled={blocked()} onClick={props.selection.clear}>Clear selection</button>
      <Show when={deletion.operation()}><button type="button" disabled={deleting()} onClick={() => void deletion.check()}>Check delete result</button>
        <button type="button" disabled={deleting()} onClick={() => deletion.dismiss()}>Close and refresh</button></Show>
      <Show when={deletion.error()}><p role="alert">{deletion.error()}</p></Show>
    </div></Show>
    <Show when={stale() || editingCells().size > 0 || pendingCellSaves() > 0}><p class="database-edit-status" role="status">
      {stale() ? "Refreshing rows after saved edits when all edits are resolved." : "Finish or cancel all cell edits before deleting a row."}
    </p></Show>
    <Show when={props.rows.length} fallback={<p class="empty">No rows on this page.</p>}>
    <div class="table-scroll" tabindex="0" role="region" aria-label="Database rows">
      <table ref={(element) => { table = element; restoreFocus(element, props); }} style={{ "--database-columns": props.columns.length }}>
        <thead><tr><Show when={props.editing}><th class="database-select-column" scope="col">Select</th></Show><For each={props.columns}>{(column) => <th scope="col">{column}</th>}</For></tr></thead>
        <tbody><For each={props.rows}>{(row, rowIndex) => <tr classList={{ "database-row-selected": key(row) !== null && selected().has(key(row) ?? "") }}>
          <Show when={props.editing}><td class="database-select-column"><label class="database-row-selector">
            <input type="checkbox" aria-label={`Select row ${rowIndex() + 1}`}
              checked={key(row) !== null && selected().has(key(row) ?? "")} disabled={deleting() || stale() || !!deletion.operation() || key(row) === null || row.some((value) => value !== null && Array.from(value).length >= 1024)} onChange={(event) => props.selection.set(key(row) ?? "", event.currentTarget.checked ? [...row] : undefined)} /></label></td></Show>
          <For each={row}>{(value, index) => <DatabaseCell value={value} edit={edit(row, props.columns[index()] ?? "")} onExpired={props.onExpired} active={active() === rowIndex() + ":" + index()}
            activate={() => setActive(rowIndex() + ":" + index())} blocked={deleting() || stale() || !!deletion.operation()}
            onEditing={(editing) => trackEdit(rowIndex() + ":" + index(), editing)} onUncertain={uncertain} tracking={props.tracking} />}</For>
        </tr>}</For></tbody>
      </table>
    </div>
    </Show>
  </>;
}

type DatabaseProps = { botId: string; table: string | null; offset: number; onExpired: () => void };

function databaseQuery(offset: number, table?: string, search = "") {
  return new URLSearchParams({
    limit: String(pageSize), offset: String(offset), ...(table === undefined ? {} : { table }), ...(search ? { q: search } : {}),
  }).toString();
}

function tablePageOffset(raw: string | null) {
  const offset = Number(raw);
  return Number.isInteger(offset) && offset >= 0 && offset <= 0xffffffff ? offset : 0;
}

function selectedUrl(botId: string, table: string, rowOffset: number, tablesOffset: number) {
  return workspaceUrl("database", botId, {
    table, ...(rowOffset ? { offset: String(rowOffset) } : {}),
    ...(tablesOffset ? { tablesOffset: String(tablesOffset) } : {}),
  });
}

function DatabaseRows(props: DatabaseProps & { tablesOffset: number; refreshTables: () => void }) {
  const [refresh, setRefresh] = createSignal(0);
  const focus: { target?: FocusTarget } = {};
  const [chosen, setChosen] = createSignal(new Map<string, (string | null)[]>());
  const selection: Selection = { rows: chosen, set: (key, row) => setChosen((previous) => { const next = new Map(previous); if (row) next.set(key, row); else next.delete(key); return next; }), clear: () => setChosen(new Map()) };
  const selectionScope = createMemo(() => JSON.stringify([props.botId, props.table]));
  createEffect(on(selectionScope, () => selection.clear(), { defer: true }));
  const [mode, setMode] = createSignal<"data" | "schema" | "query">("data");
  const features = trackedWriteFeatures(() => props.botId);
  const tracking = () => features("cell"), batchTracking = () => features("batch");
  const rows = createRead<RowPage>("database",
    () => props.table === null || mode() !== "data" ? false : databaseQuery(props.offset, props.table), props.onExpired);
  return <Show when={props.table !== null} fallback={
    <><div class="panel-head"><Icon name="database" /><h2>Query</h2>
      <TrackedWriteCapacity botId={props.botId} availability={() => features("query")} />
      <button class="database-refresh" type="button" aria-label="Refresh" title="Refresh" onClick={props.refreshTables}><Icon name="refresh" /></button>
    </div><DatabaseQuery botId={props.botId} onExpired={props.onExpired} onChanged={props.refreshTables} />
    <div class="explorer-pagination database-schema-footer" aria-hidden="true" /></>
  }>
    <div class="panel-head"><Icon name="table" /><h2 title={props.table ?? ""}>{props.table}</h2>
      <div class="database-modes" aria-label="Table view" role="group">
        <button type="button" aria-pressed={mode() === "data"} onClick={() => setMode("data")}>Data</button>
        <button type="button" aria-pressed={mode() === "schema"} onClick={() => setMode("schema")}>Schema</button>
        <button type="button" aria-pressed={mode() === "query"} onClick={() => setMode("query")}>Query</button>
      </div>
      <TrackedWriteCapacity botId={props.botId} availability={() => features("query")} />
      <button class="database-refresh" type="button" aria-label="Refresh" title="Refresh" onClick={() => {
        props.refreshTables();
        if (mode() === "data") rows.retry();
        else setRefresh((value) => value + 1);
      }}><Icon name="refresh" /></button>
    </div>
    <Show when={mode() === "data"} fallback={<>
      <Show when={mode() === "schema"} fallback={<DatabaseQuery botId={props.botId} onExpired={props.onExpired} onChanged={props.refreshTables} />}>
        <DatabaseSchema table={props.table ?? ""} onExpired={props.onExpired} refresh={refresh()} />
      </Show>
      <div class="explorer-pagination database-schema-footer" aria-hidden="true" />
    </>}>
    <ReadResult read={rows} label="rows" valid={(data) => Array.isArray(data.rows) && Array.isArray(data.columns)}>
      {(data) => <>
        <Rows {...data} selection={selection} botId={props.botId} table={props.table ?? ""} onExpired={props.onExpired} focus={focus}
          scope={`${props.table}:${props.offset}`} tracking={tracking} batchTracking={batchTracking} refresh={() => { rows.retry(); props.refreshTables(); }} />
        <PageLinks label="Row pagination" offset={props.offset}
          total={data.total} nextOffset={data.nextOffset} size={pageSize}
          href={(offset) => selectedUrl(props.botId, props.table ?? "", offset, props.tablesOffset)} />
      </>}
    </ReadResult>
    </Show>
  </Show>;
}

export function Database(props: Pick<DatabaseProps, "botId" | "onExpired">) {
  const location = useLocation();
  const [search, setSearch] = createSignal("");
  const [appliedSearch, setAppliedSearch] = createSignal("");
  let searchTimer: ReturnType<typeof setTimeout> | undefined;
  onCleanup(() => clearTimeout(searchTimer));
  const table = () => location().searchParams.get("table");
  const rowOffset = () => tablePageOffset(location().searchParams.get("offset"));
  const tablesOffset = () => table() === null ? rowOffset() : tablePageOffset(location().searchParams.get("tablesOffset"));
  const tables = createRead<TablePage>("database", () => databaseQuery(tablesOffset(), undefined, appliedSearch()), props.onExpired, readTablePage);
  const tablePage = () => {
    const response = tables.result();
    return !tables.result.loading && response?.ok && Array.isArray(response.data?.tables) ? response.data : undefined;
  };
  const tablePageUrl = (offset: number, selected = table()) => selected === null
    ? workspaceUrl("database", props.botId, { offset: String(offset) })
    : selectedUrl(props.botId, selected, rowOffset(), offset);
  function changeSearch(value: string) {
    const bounded = Array.from(value.replaceAll("\0", "")).slice(0, 128).join("");
    setSearch(bounded);
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      if (tablesOffset() !== 0) navigate(tablePageUrl(0), true);
      setAppliedSearch(bounded.trim());
    }, 350);
  }
  return <Show when={location().searchParams.get("view") !== "recovery"} fallback={<DatabaseRecovery botId={props.botId} onExpired={props.onExpired} />}>
  <Explorer title="Tables" icon="database" selection={table()} searchLabel="Search tables"
    searchHint="Search table names." search={search()} onSearch={changeSearch}
    actions={<Link href={workspaceUrl("database", props.botId, { view: "recovery" })} label="Export and restore">Recovery</Link>}
    sidebar={<ReadResult read={tables} label="tables" valid={(data) => Array.isArray(data.tables)}>
      {(data) => <TableLinks tables={data.tables} counts={data.rowCounts} table={table()} search={search()} pageOnly={data.searchScope === "page"}
        href={(name) => selectedUrl(props.botId, name, name === table() ? rowOffset() : 0, tablesOffset())} />}
    </ReadResult>}
    footer={<Show when={tablePage()}>{(page) =>
      <PageLinks label="Table pagination" offset={tablesOffset()}
        total={page().total} nextOffset={page().nextOffset} size={pageSize} href={tablePageUrl} />
    }</Show>}>
    <DatabaseRows {...props} table={table()} offset={rowOffset()} tablesOffset={tablesOffset()} refreshTables={tables.retry} />
  </Explorer></Show>;
}
