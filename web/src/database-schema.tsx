import { createEffect, For, on, Show } from "solid-js";
import { createRead, ReadResult } from "./explorer";

const schemaColumns = ["Column", "Type", "Nullable", "Default", "Key", "Extra"];
const indexColumns = ["Index", "Unique", "Position", "Column", "Type", "Prefix", "Order"];
const foreignColumns = ["Constraint", "Position", "Column", "Referenced table", "Referenced column", "On update", "On delete"];
type Column = { name: string; type: string; nullable: boolean; default: string | null; key: string; extra: string };
type Index = { name: string; unique: boolean; position: number; column: string | null; type: string; prefixLength: number | null; order: string | null };
type ForeignKey = { name: string; position: number; column: string; referencedSchema: string; referencedTable: string; referencedColumn: string; onUpdate: string | null; onDelete: string | null };
type Schema = { schema: Column[]; indexes?: Index[]; foreignKeys?: ForeignKey[] };

function Header(props: { labels: string[] }) {
  return <thead><tr><For each={props.labels}>{(label) => <th scope="col">{label}</th>}</For></tr></thead>;
}
function Indexes(props: { indexes?: Index[] }) {
  return <><h3 class="schema-section-title">Indexes</h3>
    <Show when={props.indexes} fallback={<p class="empty">Index details require an updated zone agent.</p>}>
      {(indexes) => <Show when={indexes().length} fallback={<p class="empty">No indexes.</p>}>
        <table style={{ "--database-columns": indexColumns.length }}><Header labels={indexColumns} /><tbody>
          <For each={indexes()}>{(index) => <tr><td>{index.name}</td><td>{index.unique ? "Yes" : "No"}</td>
            <td>{index.position}</td><td>{index.column ?? "—"}</td><td>{index.type}</td>
            <td>{index.prefixLength ?? "—"}</td><td>{index.order === "A" ? "Ascending" : index.order === "D" ? "Descending" : "—"}</td></tr>}</For>
        </tbody></table>
      </Show>}
    </Show>
  </>;
}
function ForeignKeys(props: { keys?: ForeignKey[] }) {
  return <><h3 class="schema-section-title">Foreign keys</h3>
    <Show when={props.keys} fallback={<p class="empty">Foreign-key details require an updated zone agent.</p>}>
      {(keys) => <Show when={keys().length} fallback={<p class="empty">No foreign keys.</p>}>
        <table style={{ "--database-columns": foreignColumns.length }}><Header labels={foreignColumns} /><tbody>
          <For each={keys()}>{(key) => <tr><td>{key.name}</td><td>{key.position}</td><td>{key.column}</td>
            <td>{key.referencedSchema}.{key.referencedTable}</td><td>{key.referencedColumn}</td>
            <td>{key.onUpdate ?? "Unavailable"}</td><td>{key.onDelete ?? "Unavailable"}</td></tr>}</For>
        </tbody></table>
      </Show>}
    </Show>
  </>;
}
export function DatabaseSchema(props: { table: string; onExpired: () => void; refresh: number }) {
  const read = createRead<Schema>("database",
    () => new URLSearchParams({ table: props.table, schema: "1" }).toString(), props.onExpired);
  createEffect(on(() => props.refresh, () => read.retry(), { defer: true }));
  return <ReadResult read={read} label="schema" valid={(data) => Array.isArray(data.schema)}>
    {(data) => <div class="table-scroll" tabindex="0" role="region" aria-label="Table schema">
      <table style={{ "--database-columns": schemaColumns.length }}><Header labels={schemaColumns} /><tbody>
        <For each={data.schema}>{(column) => <tr>
          <td>{column.name}</td><td>{column.type}</td><td>{column.nullable ? "Yes" : "No"}</td>
          <td>{column.default ?? "—"}</td><td>{column.key || "—"}</td><td>{column.extra || "—"}</td>
        </tr>}</For>
      </tbody></table>
      <Indexes indexes={data.indexes} /><ForeignKeys keys={data.foreignKeys} />
    </div>}
  </ReadResult>;
}
