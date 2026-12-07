import { createSignal, For, Show } from "solid-js";
import { queryDatabase } from "./api";
import { writeOutcomeUnknown, writeOutcomeWarning } from "./database-write";
import { trackedWriteState } from "./tracked-write-state";
import { TrackedWriteControls } from "./tracked-write-controls";

export function DatabaseQuery(props: { botId: string; onExpired: () => void }) {
  const [sql, setSql] = createSignal("");
  const [busy, setBusy] = createSignal(false);
  const [error, setError] = createSignal("");
  const [track, setTrack] = createSignal(true);
  const tracked = trackedWriteState(() => props.botId, props.onExpired);
  const [result, setResult] = createSignal<{ columns: string[]; rows: (string | null)[][]; truncated: boolean; readOnly: boolean; affectedRows?: number }>();
  async function run(event: SubmitEvent) {
    event.preventDefault();
    const write = /^\s*(insert|update|delete)\s/i.test(sql());
    if (write && !window.confirm("Run this write? It can change or delete data and may activate triggers.")) return;
    setBusy(true); setError(""); setResult(undefined);
    if (write && track()) {
      await tracked.submit(sql());
      setBusy(false);
      return;
    }
    const response = await queryDatabase(props.botId, sql(), write);
    setBusy(false);
    if (!response.ok) {
      if (response.status === 401) props.onExpired();
      setError(write && writeOutcomeUnknown(response.status)
        ? writeOutcomeWarning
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
      <label><input type="checkbox" checked={track()} onChange={(event) => setTrack(event.currentTarget.checked)} /> Track confirmed writes</label>
      <Show when={!track()}><small>Untracked writes can have an unknown outcome after a lost response.</small></Show>
      <div><small>SELECT returns up to 100 rows. Writes require confirmation.</small><button type="submit" disabled={busy()}>{busy() ? "Running…" : "Run query"}</button></div>
      <Show when={error()}><p role="alert">{error()}</p></Show>
    </form>
    <TrackedWriteControls state={tracked} />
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
