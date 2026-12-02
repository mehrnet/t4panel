import { createEffect, createSignal, on, Show } from "solid-js";
import { importTable } from "./api";
import { writeOutcomeUnknown, writeOutcomeWarning } from "./database-write";

function importError(status: number) {
  return status === 409 ? "Import failed. Existing rows or constraints may conflict. Transactional changes were rolled back; triggers may have other effects."
    : status === 412 ? "The export's column types or settings differ from this table. Import was not applied."
    : status === 413 ? "The upload exceeds the server's request size limit. Choose a smaller export."
    : status === 400 ? "The export is incomplete, altered, from an older format, or incompatible with this table."
    : "Import could not be completed. If it timed out, check the table before retrying.";
}

export function DatabaseImport(props: { botId: string; table: string; onExpired: () => void; onApplied: () => void }) {
  const [sql, setSql] = createSignal("");
  const [rows, setRows] = createSignal<number>();
  const [message, setMessage] = createSignal("");
  const [busy, setBusy] = createSignal(false);
  let dialog!: HTMLDialogElement;
  createEffect(on(() => props.table, () => { setSql(""); setRows(undefined); setMessage(""); dialog?.close(); }, { defer: true }));
  async function upload(file?: File) {
    const table = props.table;
    setSql(""); setRows(undefined); setMessage("");
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".sql") || file.size > 16 * 1024 * 1024) { setMessage("Choose a .sql file no larger than 16 MiB."); return; }
    setBusy(true);
    try { const text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer()); if (props.table === table) setSql(text); }
    catch { setMessage("The file could not be read as UTF-8."); }
    finally { setBusy(false); }
  }
  async function run(apply: boolean) {
    const table = props.table;
    if (!sql() || busy() || (apply && rows() === undefined)) return;
    if (apply && !window.confirm(`Insert ${rows()} row(s) into ${props.table}? This can activate database triggers.`)) return;
    setBusy(true); setMessage("");
    const result = await importTable(props.botId, table, sql(), apply);
    setBusy(false);
    if (props.table !== table) return;
    if (!result.ok) {
      setRows(undefined);
      if (result.status === 401) props.onExpired();
      setMessage(apply && writeOutcomeUnknown(result.status) ? writeOutcomeWarning : importError(result.status));
      return;
    }
    const conflicts = result.data.existingKeyConflicts; setRows(conflicts && conflicts > 0 ? undefined : result.data.rows); setMessage(apply ? `Inserted ${result.data.rows} row(s).` : `Preview: ${result.data.rows} row(s). ${conflicts == null ? "Primary key conflicts cannot be checked." : `${conflicts} row(s) match existing primary keys.`} ${result.data.schemaVerified ? "Column schema matches." : "This older export has no column schema fingerprint; types have not been compared."} Other constraints and duplicate rows within the file are checked during import.`);
    if (apply) { setSql(""); setRows(undefined); props.onApplied(); }
  }
  return <>
    <button type="button" title="Import rows from a t4panel table export" onClick={() => dialog.showModal()}>Import SQL</button>
    <dialog class="file-action-dialog" ref={dialog} onCancel={(event) => { if (busy()) event.preventDefault(); }}>
      <div class="file-action-heading"><div><h2>Import table rows</h2><p>{props.table}</p></div>
        <button type="button" class="file-action-close" aria-label="Close" disabled={busy()} onClick={() => dialog.close()}>×</button></div>
      <div class="file-action-fields"><p>Import up to 10,000 rows from a current t4panel table export. Older exports without an integrity footer are not supported. Schema and other SQL are never executed. Existing rows are not replaced.</p>
        <label>SQL file<input type="file" accept=".sql" disabled={busy()} onChange={(event) => void upload(event.currentTarget.files?.[0])} /></label>
        <Show when={message()}><p role="status">{message()}</p></Show></div>
      <div class="file-action-footer"><button type="button" disabled={busy() || !sql()} onClick={() => void run(false)}>Preview</button>
        <button type="button" class="primary" disabled={busy() || rows() === undefined} onClick={() => void run(true)}>Import rows</button></div>
    </dialog>
  </>;
}
