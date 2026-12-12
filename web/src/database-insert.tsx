import { createSignal, For, Show } from "solid-js";
import { changeDatabaseRow } from "./api";
import { createRead, ReadResult } from "./explorer";
import { writeOutcomeUnknown, writeOutcomeWarning } from "./database-write";

type Column = { name: string; type: string; nullable: boolean; default: string | null; extra: string };
type Field = { include: boolean; nullValue: boolean; value: string };
export function DatabaseInsert(props: { botId: string; table: string; close: () => void; saved: () => void; onExpired: () => void }) {
  const schema = createRead<{ schema: Column[] }>("database",
    () => new URLSearchParams({ table: props.table, schema: "1" }).toString(), props.onExpired);
  const [fields, setFields] = createSignal<Record<string, Field>>({});
  const [busy, setBusy] = createSignal(false); const [error, setError] = createSignal("");
  const field = (name: string) => fields()[name] ?? { include: false, nullValue: false, value: "" };
  const update = (name: string, partial: Partial<Field>) => setFields((old) => ({ ...old, [name]: { ...field(name), ...partial } }));
  async function save(event: SubmitEvent) {
    event.preventDefault(); setBusy(true); setError("");
    const values: Record<string, string | null> = {};
    for (const [key, value] of Object.entries(fields())) if (value.include) values[key] = value.nullValue ? null : value.value;
    if (!Object.keys(values).length) { setBusy(false); setError("Select at least one column."); return; }
    const result = await changeDatabaseRow(props.botId, { action: "insert", table: props.table, values });
    setBusy(false);
    if (!result.ok) { if (result.status === 401) props.onExpired(); setError(result.error === "session_moved_retry" ? "Your bot moved to another zone. Try inserting again." : writeOutcomeUnknown(result.status) ? writeOutcomeWarning : "Could not insert this row. Check values and database permissions."); return; }
    props.saved(); props.close();
  }
  return <form class="database-insert" onSubmit={save}>
    <ReadResult read={schema} label="schema" valid={(data) => Array.isArray(data.schema)}>
      {(data) => <div class="database-insert-fields"><For each={data.schema.filter((column) => !/generated/i.test(column.extra))}>{(column) =>
        <div class="database-insert-row"><label><input type="checkbox" checked={field(column.name).include}
          onChange={(event) => update(column.name, { include: event.currentTarget.checked })} />{column.name} <small>{column.type}</small></label>
          <input aria-label={`${column.name} value`} disabled={!field(column.name).include || field(column.name).nullValue}
            value={field(column.name).value} onInput={(event) => update(column.name, { value: event.currentTarget.value })} />
          <Show when={column.nullable}><label><input type="checkbox" disabled={!field(column.name).include}
            checked={field(column.name).nullValue} onChange={(event) => update(column.name, { nullValue: event.currentTarget.checked })} />NULL</label></Show>
        </div>}</For></div>}
    </ReadResult>
    <Show when={error()}><p role="alert">{error()}</p></Show>
    <div class="database-insert-actions"><button type="button" disabled={busy()} onClick={props.close}>Cancel</button>
      <button class="primary" type="submit" disabled={busy()}>{busy() ? "Adding…" : "Add row"}</button></div>
  </form>;
}
