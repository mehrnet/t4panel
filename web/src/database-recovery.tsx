import { createEffect, createSignal, For, on, Show } from "solid-js";
import { DatabaseExport } from "./database-export";
import { DatabaseImport } from "./database-import";
import { createRead, ReadResult } from "./explorer";
import { Link, workspaceUrl } from "./navigation";
import { TrackedWriteCapacity } from "./tracked-write-capacity";
import { trackedWriteAvailability } from "./tracked-write-availability";

type TablePage = { tables: string[]; nextOffset: number | null; total?: number };
const pageSize = 25;

export function DatabaseRecovery(props: { botId: string; onExpired: () => void }) {
  const [table, setTable] = createSignal("");
  const [offset, setOffset] = createSignal(0);
  const tracking = trackedWriteAvailability(() => props.botId, "import");
  const tables = createRead<TablePage>("database", () => new URLSearchParams({
    limit: String(pageSize), offset: String(offset()),
  }).toString(), props.onExpired);
  createEffect(on(() => props.botId, () => { setTable(""); setOffset(0); tables.retry(); }, { defer: true }));
  return <section class="panel" style={{ padding: "1.25rem", display: "grid", gap: "1rem" }}>
    <div class="panel-head"><h2>Table export and import</h2><TrackedWriteCapacity botId={props.botId} availability={tracking} />
      <Link href={workspaceUrl("database", props.botId)}>Back to tables</Link></div>
    <p>Export or import rows for one existing table. This is not a full database or bot backup.</p>
    <ReadResult read={tables} label="tables" valid={(data) => Array.isArray(data.tables)}>
      {(page) => <>
        <label>Table <select value={table()} onChange={(event) => setTable(event.currentTarget.value)}>
          <option value="">Select a table</option>
          <Show when={table() && !page.tables.includes(table())}><option value={table()}>{table()}</option></Show>
          <For each={page.tables}>{(name) => <option value={name}>{name}</option>}</For>
        </select></label>
        <nav aria-label="Table selection pages" style={{ display: "flex", gap: ".5rem", "align-items": "center" }}>
          <button type="button" disabled={offset() === 0} aria-label="Previous table page" onClick={() => setOffset(Math.max(0, offset() - pageSize))}>‹</button>
          <span>Page {Math.floor(offset() / pageSize) + 1}{page.total === undefined ? "" : ` / ${Math.max(1, Math.ceil(page.total / pageSize))}`}</span>
          <button type="button" disabled={page.nextOffset === null} aria-label="Next table page" onClick={() => setOffset(page.nextOffset ?? offset())}>›</button>
          <button type="button" onClick={tables.retry}>Refresh</button>
        </nav>
        <Show when={!page.tables.length && offset() === 0}><p>No tables available.</p></Show>
      </>}
    </ReadResult>
    <Show when={table().length > 0 && !tables.result.loading && tables.result()?.ok}><div style={{ display: "flex", gap: ".5rem", "flex-wrap": "wrap" }}>
      <DatabaseExport botId={props.botId} table={table()} onExpired={props.onExpired} />
      <DatabaseImport botId={props.botId} table={table()} onExpired={props.onExpired} onApplied={() => {}} />
    </div></Show>
    <p>Exports support compatible InnoDB tables up to 16 MiB and 10,000 rows. Imports add rows and do not replace existing records.</p>
  </section>;
}
