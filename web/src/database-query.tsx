import { createSignal, For, Show } from "solid-js";
import { queryDatabase } from "./api";

export function DatabaseQuery(props: { botId: string; onExpired: () => void }) {
  const [sql, setSql] = createSignal("");
  const [busy, setBusy] = createSignal(false);
  const [error, setError] = createSignal("");
  const [result, setResult] = createSignal<{ columns: string[]; rows: (string | null)[][]; truncated: boolean; readOnly: boolean; affectedRows?: number }>();
  async function run(event: SubmitEvent) {
    event.preventDefault();
    const write = /^\s*(insert|update|delete)\s/i.test(sql());
    if (write && !window.confirm("Run this write? It can change or delete data and may activate triggers.")) return;
    setBusy(true); setError(""); setResult(undefined);
    const response = await queryDatabase(props.botId, sql(), write);
    setBusy(false);
    if (!response.ok) {
      if (response.status === 401) props.onExpired();
      setError(write && (response.status === 0 || response.status === 408 || response.status >= 500)
        ? "The connection or service failed. The write may have completed; inspect the data before retrying."
        : response.status === 400 ? "Enter one SELECT, INSERT, UPDATE or DELETE statement without comments."
        : response.status === 403 ? "Database writes are not enabled for this bot."
        : response.status === 413 ? "The result is too large. Select fewer or shorter columns and try again."
        : response.status === 503 ? "The query timed out or the service is unavailable. The outcome may be unknown; refresh before retrying."
        : "The query could not be run. Check the statement and database permissions.");
      return;
    }
    setResult(response.data);
  }
  return <div class="database-query">
    <form onSubmit={run}>
      <label for="database-sql">SQL query</label>
      <textarea id="database-sql" value={sql()} required spellcheck={false}
        placeholder="SELECT * FROM your_table" onInput={(event) => setSql(event.currentTarget.value)} />
      <div><small>SELECT returns up to 100 rows. Writes require confirmation.</small><button type="submit" disabled={busy()}>{busy() ? "Running…" : "Run query"}</button></div>
      <Show when={error()}><p role="alert">{error()}</p></Show>
    </form>
    <Show when={result()}>{(data) => <div class="table-scroll" role="region" aria-label="Query results" tabindex="0">
      <Show when={!data().readOnly}><p class="empty">Affected rows: {data().affectedRows ?? 0}</p></Show>
      <Show when={data().readOnly}>
      <Show when={data().rows.length} fallback={<p class="empty">No rows returned.</p>}>
        <table><thead><tr><For each={data().columns}>{(column) => <th>{column}</th>}</For></tr></thead>
          <tbody><For each={data().rows}>{(row) => <tr><For each={row}>{(value) => <td>{value ?? "NULL"}</td>}</For></tr>}</For></tbody></table>
      </Show><Show when={data().truncated}><p class="empty">Results limited to 100 rows.</p></Show>
      </Show>
    </div>}</Show>
  </div>;
}
