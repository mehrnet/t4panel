import { createResource, createSignal, Show } from "solid-js";
import { freshSession } from "./api";
import { setBotScheduler } from "./scheduler-api";
import { RuntimeControls } from "./runtime-controls";

type Report = { lifecycle: { state: string; canChange: boolean }; php: { health: string }; webhook: { health: string }; scheduler: { health: string; enabled?: boolean | null; activity?: string; lastStart?: number | null; lastFinish?: number | null; exitCode?: number | null; attempts?: number; succeeded?: number; failed?: number; skippedOrExit75?: number; overlapSkips?: number; capacitySkips?: number; interrupted?: number }; logs: { phpErrorTail: string | null } };
const when = (seconds: number | null | undefined) => seconds == null ? "Not reported" : new Date(seconds * 1000).toLocaleString();
async function runtimeReport(botId: string) {
  const result = await freshSession(botId);
  if (!result.ok) return undefined;
  const session = result.data;
  try {
    const response = await fetch(`${session.zoneEndpoint}/v1/php/${botId}/runtime`, { headers: { Authorization: "Bearer " + session.accessToken }, cache: "no-store", redirect: "error", signal: AbortSignal.timeout(15000) });
    return response.ok ? await response.json() as Report : undefined;
  } catch { return undefined; }
}
export function RuntimeStatus(props: { botId: string }) {
  const [status, { refetch }] = createResource(() => props.botId, runtimeReport);
  const [schedulerBusy, setSchedulerBusy] = createSignal(false);
  const [schedulerMessage, setSchedulerMessage] = createSignal("");
  async function changeScheduler(enabled: boolean) {
    setSchedulerBusy(true);
    setSchedulerMessage("");
    const result = await setBotScheduler(props.botId, enabled);
    setSchedulerBusy(false);
    if (!result.ok) {
      setSchedulerMessage(result.status === 409
        ? "The bot must be running with a ready PHP runtime before scheduled runs can be enabled."
        : "Could not update the scheduled runner.");
    } else if (enabled) {
      setSchedulerMessage(result.data.applied
        ? result.data.pendingDrain
          ? "Scheduled runs are enabled. The existing cron is finishing before another run starts."
          : `Scheduled runs enabled with PHP ${result.data.phpVersion ?? "selected"}.`
        : "The scheduler has not acknowledged the change yet.");
    } else {
      setSchedulerMessage(result.data.pendingDrain
        ? "New runs are disabled. The current cron is finishing."
        : result.data.applied ? "Scheduled runs disabled." : "The scheduler will apply this change when it is available.");
    }
    void refetch();
  }
  return <section class="panel">
    <div class="panel-head"><h2>Bot health</h2><button type="button" disabled={status.loading} onClick={() => void refetch()}>Refresh</button></div>
    <Show when={!status.loading} fallback={<p>Loading bot health…</p>}>
      <Show when={status()} fallback={<p>Bot health is unavailable.</p>}>
        {(report) => <><dl class="placement">
          <div><dt>Runtime state</dt><dd>{report().lifecycle.state}</dd></div>
          <div><dt>PHP socket</dt><dd>{report().php.health}</dd></div>
          <div><dt>Webhook delivery</dt><dd>{report().webhook.health}</dd></div>
          <div><dt>Scheduler</dt><dd>{report().scheduler.health}</dd></div>
          <div><dt>Scheduled runs</dt><dd>{report().scheduler.enabled == null ? "Unknown" : report().scheduler.enabled ? "Enabled" : "Disabled"}</dd></div>
          <Show when={report().scheduler.health === "active"}>
            <div><dt>Current cron</dt><dd>{report().scheduler.activity ?? "Unknown"}</dd></div>
            <div><dt>Last cron started</dt><dd>{when(report().scheduler.lastStart)}</dd></div>
            <div><dt>Last cron finished</dt><dd>{when(report().scheduler.lastFinish)}</dd></div>
            <div><dt>Last cron result</dt><dd>{report().scheduler.exitCode === 75 ? "Skipped or exited 75" : report().scheduler.exitCode == null ? "Not reported" : report().scheduler.exitCode === 0 ? "Succeeded" : `Failed (${report().scheduler.exitCode})`}</dd></div>
            <Show when={report().scheduler.attempts != null}>
              <div><dt>Cron attempts</dt><dd>{report().scheduler.attempts}</dd></div>
              <div><dt>Cron successes</dt><dd>{report().scheduler.succeeded}</dd></div>
              <div><dt>Cron failures</dt><dd>{report().scheduler.failed}</dd></div>
              <div><dt>Skipped or exit 75</dt><dd>{report().scheduler.skippedOrExit75}</dd></div>
              <div><dt>Skipped while running</dt><dd>{report().scheduler.overlapSkips}</dd></div>
              <div><dt>Skipped at zone capacity</dt><dd>{report().scheduler.capacitySkips ?? "Not reported"}</dd></div>
              <div><dt>Tracking interrupted by restart</dt><dd>{report().scheduler.interrupted}</dd></div>
            </Show>
          </Show>
        </dl><h3>Recent PHP errors</h3><Show when={report().logs.phpErrorTail} fallback={<p>No readable PHP error log.</p>}>
          {(log) => <pre style={{ "white-space": "pre-wrap", "max-height": "14rem", overflow: "auto" }}>{log()}</pre>}
        </Show>
        <Show when={report().lifecycle.canChange}>
          <RuntimeControls botId={props.botId} state={report().lifecycle.state} refresh={() => void refetch()} />
          <Show when={typeof report().scheduler.enabled === "boolean"}>
            <div class="runtime-controls">
              <button type="button" disabled={schedulerBusy()} onClick={() => void changeScheduler(!report().scheduler.enabled)}>
                {report().scheduler.enabled ? "Disable scheduled runs" : "Enable scheduled runs"}
              </button>
              <Show when={schedulerMessage()}><p role="status">{schedulerMessage()}</p></Show>
            </div>
          </Show>
        </Show></>}
      </Show>
    </Show>
  </section>;
}
