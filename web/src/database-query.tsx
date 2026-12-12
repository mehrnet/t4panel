import { createEffect, createSignal, on, Show } from "solid-js";
import { queryDatabase } from "./api";
import { DatabaseQueryResult, type QueryResult } from "./database-query-result";
import { writeOutcomeUnknown, writeOutcomeWarning } from "./database-write";
import { trackedWriteState } from "./tracked-write-state";
import { TrackedWriteControls } from "./tracked-write-controls";
import { trackedWriteAvailability } from "./tracked-write-availability";

function confirmWrite(untracked: boolean, schema: boolean) {
  if (schema) return window.confirm("Run this schema change? It can delete data and may be partially applied even if it fails."
    + (untracked ? " A lost response may leave its outcome unknown." : ""));
  return window.confirm(untracked
    ? "Run this untracked write? It can change data, and a lost response may leave its outcome unknown."
    : "Run this write? It can change or delete data and may activate triggers.");
}

function queryError(status: number, write: boolean, schema: boolean) {
  return write && writeOutcomeUnknown(status) ? writeOutcomeWarning
    : schema && status === 422 ? "The schema change failed and may be partially applied. Inspect the database before retrying."
    : status === 400 ? "Enter one supported query or table/index schema change without comments."
    : status === 403 ? "Database writes are not enabled for this bot."
    : status === 413 ? "The result is too large. Select fewer or shorter columns and try again."
    : status === 503 ? "The query timed out or the service is unavailable. The outcome may be unknown; refresh before retrying."
    : "The query could not be run. Check the statement and database permissions.";
}

export function DatabaseQuery(props: { botId: string; onExpired: () => void; onChanged: () => void }) {
  const [sql, setSql] = createSignal("");
  const [busy, setBusy] = createSignal(false);
  const [error, setError] = createSignal("");
  const [track, setTrack] = createSignal(true);
  const tracked = trackedWriteState(() => props.botId, props.onExpired);
  createEffect(on(tracked.record, (record) => { if (record?.status === "completed") props.onChanged(); }, { defer: true }));
  const availability = trackedWriteAvailability(() => props.botId);
  const isSchemaWrite = () => /^\s*(create|alter|drop|truncate|rename)\s/i.test(sql());
  const isWrite = () => isSchemaWrite() || /^\s*(insert|update|delete)\s/i.test(sql());
  const [result, setResult] = createSignal<QueryResult>();
  async function run(event: SubmitEvent) {
    event.preventDefault();
    const schema = isSchemaWrite(), write = isWrite(), botId = props.botId, statement = sql();
    if (write && availability() === "loading") return;
    if (write && !confirmWrite(!track() || availability() === "unsupported", schema)) return;
    setBusy(true); setError(""); setResult(undefined);
    if (write && track() && availability() !== "unsupported") {
      await tracked.submit(statement);
      setBusy(false);
      return;
    }
    const response = await queryDatabase(botId, statement, write);
    setBusy(false);
    if (props.botId !== botId) return;
    if (!response.ok) {
      if (response.status === 401) props.onExpired();
      setError(response.error === "session_moved_retry" ? "Your bot moved to another zone. Run the query again."
        : queryError(response.status, write, schema));
      return;
    }
    setResult(response.data);
    if (write) props.onChanged();
  }
  return <div class="database-query">
    <form onSubmit={run}>
      <label for="database-sql">SQL query</label>
      <textarea id="database-sql" value={sql()} required spellcheck={false}
        placeholder="SELECT * FROM your_table" onInput={(event) => setSql(event.currentTarget.value)} />
      <Show when={availability() !== "unsupported"}><label><input type="checkbox" checked={track()} onChange={(event) => setTrack(event.currentTarget.checked)} /> Track confirmed writes</label></Show>
      <Show when={availability() === "unknown"}><small>Could not check tracking. Uncheck tracking to explicitly use an untracked write.</small></Show>
      <Show when={!track() || availability() === "unsupported"}><small>Untracked writes can have an unknown outcome after a lost response.</small></Show>
      <div><small>SELECT returns up to 100 rows. Writes require confirmation.</small><button type="submit" disabled={busy() || (isWrite() && availability() === "loading")}>{busy() ? "Running…" : "Run query"}</button></div>
      <Show when={error()}><p role="alert">{error()}</p></Show>
    </form>
    <Show when={availability() !== "unsupported" || tracked.history().length > 0}><TrackedWriteControls state={tracked} /></Show>
    <Show when={result()}>{(data) => <DatabaseQueryResult data={data()} />}</Show>
  </div>;
}
