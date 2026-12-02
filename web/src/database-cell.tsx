import { createEffect, createSignal, Show } from "solid-js";
import { saveDatabaseCell } from "./api";
import { writeOutcomeUnknown, writeOutcomeWarning } from "./database-write";

const timestamp = /^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?: ?(?:Z|[+-]\d{2}:?\d{2}))?)?$/;

function adjacentCell(cell: HTMLTableCellElement, key: string, shift = false) {
  const row = cell.parentElement as HTMLTableRowElement;
  let target: Element | null | undefined;
  switch (key) {
    case "ArrowLeft": target = cell.previousElementSibling; break;
    case "ArrowRight": target = cell.nextElementSibling; break;
    case "ArrowUp": target = (row.previousElementSibling as HTMLTableRowElement | null)?.cells[cell.cellIndex]; break;
    case "ArrowDown": target = (row.nextElementSibling as HTMLTableRowElement | null)?.cells[cell.cellIndex]; break;
    case "Tab": target = shift ? cell.previousElementSibling : cell.nextElementSibling; break;
    default: return;

  }
  return target instanceof HTMLTableCellElement && target.hasAttribute("tabindex") ? target : undefined;
}

export type CellEdit = { botId: string; table: string; column: string; key: string; nullable: boolean };
export const [pendingCellSaves, setPendingCellSaves] = createSignal(0);
export const [confirmedCellSave, setConfirmedCellSave] = createSignal<(CellEdit & { value: string | null })>();

type CellProps = {
  value: string | null; edit?: CellEdit; active: boolean; activate: () => void;
  onExpired: () => void; onEditing: (editing: boolean) => void; blocked: boolean;
};

function createCellEdit(props: CellProps) {
  const [value, setValue] = createSignal(props.value);
  const [draft, setDraft] = createSignal<string>();
  const [touched, setTouched] = createSignal(false);
  const [busy, setBusy] = createSignal(false);
  const [error, setError] = createSignal("");
  createEffect(() => { setValue(props.value); });
  const editable = () => !!props.edit && !props.blocked && Array.from(value() ?? "").length < 1024;
  function cancel() { setDraft(undefined); setError(""); setTouched(false); props.onEditing(false); }
  function open() {
    if (editable() && draft() === undefined) { props.onEditing(true); setDraft(value() ?? ""); }
  }
  async function save(next: () => void, makeNull = false) {
    const edit = props.edit;
    const text = draft();
    if (!edit || text === undefined || busy()) return;
    if (makeNull && !edit.nullable) return;
    const resultValue = makeNull ? null : text;
    if (resultValue === value() || (value() === null && text === "" && !touched() && !makeNull)) { cancel(); next(); return; }
    setBusy(true);
    setPendingCellSaves((count) => count + 1);
    setError("");
    try {
      const result = await saveDatabaseCell(edit.botId, {
        table: edit.table, column: edit.column, key: edit.key, expected: value(), value: resultValue,
      });
      if (!result.ok) {
        if (result.status === 401) props.onExpired();
        setError(result.status === 409 ? "This cell changed. Refresh the table before editing it again."
          : writeOutcomeUnknown(result.status) ? writeOutcomeWarning
          : "The cell could not be saved. Your edit is still here.");
        return;
      }
      setValue(resultValue); setConfirmedCellSave({ ...edit, value: resultValue });
      cancel(); next();
    } catch { setError(writeOutcomeWarning); }
    finally { setBusy(false); setPendingCellSaves((count) => count - 1); }
  }
  return { value, draft, setDraft: (text: string) => { setDraft(text); setTouched(true); }, busy, error, editable, cancel, open, save };
}

export function DatabaseCell(props: CellProps) {
  const edit = createCellEdit(props);
  let cell!: HTMLTableCellElement;
  const compact = () => {
    const value = edit.value();
    return value !== null && (timestamp.test(value) || /^[^\s]{1,40}$/.test(value));
  };
  function navigate(event: KeyboardEvent) {
    if (event.target !== cell) return;
    if (event.key === "Enter" || event.key === "F2") { event.preventDefault(); edit.open(); return; }
    if (!event.key.startsWith("Arrow")) return;
    event.preventDefault();
    adjacentCell(cell, event.key)?.focus();
  }
  function inputKey(event: KeyboardEvent) {
    if (event.isComposing || edit.busy()) return;
    if (event.altKey && event.key.toLowerCase() === "n" && props.edit?.nullable) {
      event.preventDefault(); void edit.save(() => cell.focus(), true); return;
    }
    if (event.key === "Escape") { event.preventDefault(); edit.cancel(); cell.focus(); return; }
    if (event.key !== "Enter" && event.key !== "Tab") return;
    event.preventDefault();
    const key = event.key === "Enter" ? (event.shiftKey ? "ArrowUp" : "ArrowDown") : event.key;
    const next = adjacentCell(cell, key, event.shiftKey) ?? cell;
    void edit.save(() => { if (cell.contains(document.activeElement) || document.activeElement === document.body) next.focus(); });
  }
  return <td ref={cell} tabindex={props.active ? 0 : -1} onFocusIn={props.activate}
    title={edit.editable() ? "Double-click or press Enter to edit" : "Read-only cell"}
    onDblClick={(event) => { if (event.target !== cell.querySelector("input")) edit.open(); }}
    onClick={(event) => { if (event instanceof PointerEvent && event.pointerType === "touch" && edit.draft() === undefined) edit.open(); }}
    onKeyDown={navigate}>
    <Show when={edit.draft() !== undefined} fallback={
      <div class="database-cell" classList={{ "database-cell-compact": compact() }}>
        {edit.value() === null ? <span class="null">NULL</span>
          : edit.value() === "" ? <span class="null">Empty</span> : edit.value()}
      </div>
    }>
      <input class="database-cell-input" aria-label="Cell value" value={edit.draft()} readOnly={edit.busy()}
        ref={(input) => queueMicrotask(() => { if (input.isConnected) { input.focus(); input.select(); } })}
        onInput={(event) => edit.setDraft(event.currentTarget.value)} onKeyDown={inputKey}
        onBlur={() => { if (!edit.error()) void edit.save(() => {}); }} />
      <Show when={props.edit?.nullable}><button type="button" class="database-cell-null" disabled={edit.busy()}
        title="Set this cell to NULL (Alt+N)" onPointerDown={(event) => event.preventDefault()}
        onClick={() => void edit.save(() => cell.focus(), true)}>Set NULL</button></Show>
      <Show when={edit.error()}><small class="database-cell-error" role="alert">{edit.error()}</small></Show>
    </Show>
  </td>;
}
