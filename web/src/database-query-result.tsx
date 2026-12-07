import { For, Show } from "solid-js";

export type QueryResult = {
  columns: string[]; rows: (string | null)[][]; truncated: boolean; readOnly: boolean; affectedRows?: number;
};

export function DatabaseQueryResult(props: { data: QueryResult }) {
  return <div class="table-scroll" role="region" aria-label="Query results" tabindex="0">
    <Show when={!props.data.readOnly}><p class="empty">Affected rows: {props.data.affectedRows ?? 0}</p></Show>
    <Show when={props.data.readOnly}>
      <Show when={props.data.rows.length} fallback={<p class="empty">No rows returned.</p>}>
        <table><thead><tr><For each={props.data.columns}>{(column) => <th>{column}</th>}</For></tr></thead>
          <tbody><For each={props.data.rows}>{(row) => <tr><For each={row}>{(value) => <td>{value ?? "NULL"}</td>}</For></tr>}</For></tbody></table>
      </Show><Show when={props.data.truncated}><p class="empty">Results limited to 100 rows.</p></Show>
    </Show>
  </div>;
}
