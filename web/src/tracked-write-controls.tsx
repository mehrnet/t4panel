import { For, Show } from "solid-js";
import type { trackedWriteState } from "./tracked-write-state";

export function TrackedWriteControls(props: { state: ReturnType<typeof trackedWriteState> }) {
  const state = props.state;
  return <section class="tracked-write" aria-label="Tracked write status">
    <label for="tracked-write-id">Write operation ID</label>
    <Show when={state.history().length > 1}>
      <select aria-label="Recent write operations" value={state.id()} onChange={(event) => state.selectId(event.currentTarget.value)}>
        <For each={state.history()}>{(id) => <option value={id}>{id}</option>}</For>
      </select>
    </Show>
    <div><input id="tracked-write-id" value={state.id()} spellcheck={false} autocomplete="off"
      placeholder="32-character operation ID" onInput={(event) => state.selectId(event.currentTarget.value)} />
      <button type="button" disabled={state.checking()} onClick={() => void state.check()}>
        {state.checking() ? "Checking…" : "Check result"}
      </button></div>
    <button type="button" disabled={state.discovery.finding()} onClick={() => void state.discovery.find()}>
      {state.discovery.finding() ? "Finding…" : "Find IDs on this zone"}
    </button>
    <small>An absent ID does not prove a write did not happen.</small>
    <Show when={state.discovery.message()}><p role="status">{state.discovery.message()}</p></Show>
    <Show when={state.message()}><p role="alert">{state.message()}</p></Show>
    <Show when={state.record()}>{(record) => <p role="status">
      {record().status === "completed" ? `Completed. Affected rows: ${record().affectedRows}.`
        : record().status === "unconfirmed" ? "Still running or outcome not confirmed. Check again; inspect the data before retrying."
        : "The outcome could not be confirmed. Inspect the data before retrying."}
    </p>}</Show>
  </section>;
}
