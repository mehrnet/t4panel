import { createResource, createSignal, For, Show } from "solid-js";
import { phpVersions } from "./api";

export function PhpSettings(props: { botId: string }) {
  const [versions, { refetch }] = createResource(() => props.botId, (id) => phpVersions(id));
  const [selected, setSelected] = createSignal("");
  const [busy, setBusy] = createSignal(false);
  const [message, setMessage] = createSignal("");
  const data = () => { const result = versions(); return result?.ok ? result.data : undefined; };
  async function save(event: SubmitEvent) {
    event.preventDefault();
    if (!selected() || selected() === data()?.current) return;
    setBusy(true); setMessage("");
    const result = await phpVersions(props.botId, selected());
    setBusy(false);
    if (!result.ok) { setMessage(result.error === "session_moved_retry" ? "Your bot moved to another zone. Try again."
      : result.status === 0 || result.status >= 500 ? "The change could not be confirmed. Refresh and check before retrying."
      : result.status === 409 ? "A scheduled job is running. Try again when it finishes."
      : result.status === 422 ? "This PHP version or a required extension is unavailable." : "Could not change PHP version."); return; }
    setMessage("PHP version updated for web and scheduled jobs."); void refetch();
  }
  return <section class="panel router-preview">
    <div class="panel-head"><h2>PHP version</h2></div>
    <Show when={!versions.loading} fallback={<p>Loading PHP versions…</p>}>
      <Show when={data()} fallback={<p>PHP version settings are unavailable.</p>}>
        {(info) => <form onSubmit={save}>
          <label for="php-version">Web and scheduled jobs</label>
          <select id="php-version" value={selected() || info().current} onChange={(e) => setSelected(e.currentTarget.value)}>
            <For each={info().installed}>{(item) => <option value={item.version}>PHP {item.fullVersion}{["7.4", "8.1"].includes(item.version) ? " (legacy)" : ""}</option>}</For>
          </select>
          <button type="submit" disabled={busy() || !selected() || selected() === info().current}>Change PHP version</button>
          <Show when={message()}><p role="status">{message()}</p></Show>
        </form>}
      </Show>
    </Show>
  </section>;
}
