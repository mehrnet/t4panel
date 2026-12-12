import { createSignal, Show } from "solid-js";
import { setBotScheduler } from "./scheduler-api";

function feedback(result: Awaited<ReturnType<typeof setBotScheduler>>, enabled: boolean) {
  if (!result.ok) return result.error === "session_moved_retry" ? "Your bot moved to another zone. Try again."
    : result.status === 0 || result.status >= 500 ? "The change could not be confirmed. Refresh and check before retrying."
    : result.status === 409
    ? "The bot must be running with a ready PHP runtime before scheduled runs can be enabled."
    : "Could not update the scheduled runner.";
  if (!result.data.applied) return "The scheduler has not acknowledged the change yet.";
  if (result.data.pendingDrain) return enabled
    ? "Scheduled runs are enabled. The existing cron is finishing before another run starts."
    : "New runs are disabled. The current cron is finishing.";
  return enabled ? `Scheduled runs enabled with PHP ${result.data.phpVersion ?? "selected"}.`
    : "Scheduled runs disabled.";
}

export function SchedulerToggle(props: { botId: string; enabled: boolean; refresh: () => void }) {
  const [busy, setBusy] = createSignal(false);
  const [message, setMessage] = createSignal("");
  async function change() {
    const enabled = !props.enabled;
    setBusy(true); setMessage("");
    setMessage(feedback(await setBotScheduler(props.botId, enabled), enabled));
    setBusy(false); props.refresh();
  }
  return <div class="runtime-controls">
    <button type="button" disabled={busy()} onClick={() => void change()}>
      {props.enabled ? "Disable scheduled runs" : "Enable scheduled runs"}
    </button>
    <Show when={message()}><p role="status">{message()}</p></Show>
  </div>;
}
