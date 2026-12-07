import { createSignal, Show } from "solid-js";
import { queryDatabase } from "./api";
import { DatabaseQueryResult, type QueryResult } from "./database-query-result";
import { writeOutcomeUnknown, writeOutcomeWarning } from "./database-write";
import { trackedWriteState } from "./tracked-write-state";
import { TrackedWriteControls } from "./tracked-write-controls";

export function DatabaseQuery(props: { botId: string; onExpired: () => void }) {
  const [sql, setSql] = createSignal("");
  const [busy, setBusy] = createSignal(false);
  const [error, setError] = createSignal("");
  const [track, setTrack] = createSignal(true);
  const tracked = trackedWriteState(() => props.botId, props.onExpired);
  const [result, setResult] = createSignal<QueryResult>();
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
    <Show when={result()}>{(data) => <DatabaseQueryResult data={data()} />}</Show>
  </div>;
}
