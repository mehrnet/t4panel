import { Show } from "solid-js";
import { DatabaseImportState, type ImportProps } from "./database-import-state";

export function DatabaseImport(props: ImportProps) {
  let dialog!: HTMLDialogElement;
  let fileInput!: HTMLInputElement;
  const state = new DatabaseImportState(props, () => { dialog?.close(); if (fileInput) fileInput.value = ""; });
  return <>
    <button type="button" title="Import rows from a t4panel table export" onClick={() => dialog.showModal()}>Import SQL</button>
    <dialog class="file-action-dialog" ref={dialog} onCancel={(event) => { if (state.busy()) event.preventDefault(); }}>
      <div class="file-action-heading"><div><h2>Import table rows</h2><p>{props.table}</p></div>
        <button type="button" class="file-action-close" aria-label="Close" disabled={state.busy()} onClick={() => dialog.close()}>×</button></div>
      <div class="file-action-fields"><p>Import up to 10,000 rows from a current t4panel table export. Older exports without an integrity footer are not supported. Schema and other SQL are never executed. Existing rows are not replaced.</p>
        <label>SQL file<input ref={fileInput} type="file" accept=".sql" disabled={state.busy() || !!state.tracker.operation()} onChange={(event) => void state.upload(event.currentTarget.files?.[0])} /></label>
        <Show when={state.tracker.operation()}><p>Operation {state.tracker.operation()}. Check its result and inspect the table before retrying.</p>
          <button type="button" disabled={state.busy()} onClick={() => void state.tracker.check()}>Check import result</button>
          <button type="button" disabled={state.busy()} onClick={() => state.dismiss()}>Close and inspect table</button></Show>
        <Show when={state.message()}><p role="status">{state.message()}</p></Show></div>
      <div class="file-action-footer"><button type="button" disabled={state.busy() || !!state.tracker.operation() || !state.sql()} onClick={() => void state.run(false)}>Preview</button>
        <button type="button" class="primary" disabled={state.busy() || !!state.tracker.operation() || state.rows() === undefined} onClick={() => void state.run(true)}>Import rows</button></div>
    </dialog>
  </>;
}
