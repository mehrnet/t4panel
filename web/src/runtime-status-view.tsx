import { Show } from "solid-js";
import { RuntimeControls } from "./runtime-controls";
import { SchedulerToggle } from "./scheduler-controls";
import { UpdateControls } from "./update-controls";
import type { UpdateStatus } from "./update-control-api";

export type Report = {
  lifecycle: { state: string; canChange: boolean };
  php: { health: string };
  webhook: { health: string; urlState?: "matching" | "other" | "absent"; pendingUpdates?: number; observedAt?: number };
  scheduler: {
    health: string; enabled?: boolean | null; activity?: string; queuedSince?: number | null; lastStart?: number | null;
    lastFinish?: number | null; exitCode?: number | null; attempts?: number; succeeded?: number;
    failed?: number; skippedOrExit75?: number; overlapSkips?: number; capacitySkips?: number; capacityCoalesced?: number;
    interrupted?: number;
  };
  logs: { phpErrorTail: string | null; cronTail?: string | null };
};

const when = (seconds: number | null | undefined) => seconds == null
  ? "Not reported" : new Date(seconds * 1000).toLocaleString();

function SchedulerMetrics(props: { scheduler: Report["scheduler"] }) {
  return <Show when={props.scheduler.health === "active" || props.scheduler.health === "error"}>
    <div><dt>Current cron</dt><dd>{props.scheduler.activity ?? "Unknown"}</dd></div>
    <Show when={props.scheduler.activity === "waiting" && props.scheduler.queuedSince != null}>
      <div><dt>Waiting since</dt><dd>{when(props.scheduler.queuedSince)}</dd></div>
    </Show>
    <div><dt>Last cron started</dt><dd>{when(props.scheduler.lastStart)}</dd></div>
    <div><dt>Last cron finished</dt><dd>{when(props.scheduler.lastFinish)}</dd></div>
    <div><dt>Last cron result</dt><dd>{props.scheduler.exitCode === 75 ? "Skipped or exited 75" : props.scheduler.exitCode == null ? "Not reported" : props.scheduler.exitCode === 0 ? "Succeeded" : `Failed (${props.scheduler.exitCode})`}</dd></div>
    <Show when={props.scheduler.attempts != null}>
      <div><dt>Cron attempts</dt><dd>{props.scheduler.attempts}</dd></div>
      <div><dt>Cron successes</dt><dd>{props.scheduler.succeeded ?? "Not reported"}</dd></div>
      <div><dt>Cron failures</dt><dd>{props.scheduler.failed ?? "Not reported"}</dd></div>
      <div><dt>Skipped or exit 75</dt><dd>{props.scheduler.skippedOrExit75 ?? "Not reported"}</dd></div>
      <div><dt>Skipped while running</dt><dd>{props.scheduler.overlapSkips ?? "Not reported"}</dd></div>
      <div><dt>Skipped at zone capacity</dt><dd>{props.scheduler.capacitySkips ?? "Not reported"}</dd></div>
      <div><dt>Combined while waiting for capacity</dt><dd>{props.scheduler.capacityCoalesced ?? "Not reported"}</dd></div>
      <div><dt>Tracking interrupted by restart</dt><dd>{props.scheduler.interrupted ?? "Not reported"}</dd></div>
    </Show>
  </Show>;
}

export function RuntimeStatusView(props: {
  botId: string; report: Report; worker?: UpdateStatus["worker"]; refresh: () => void;
}) {
  return <>
    <dl class="placement">
      <div><dt>Runtime state</dt><dd>{props.report.lifecycle.state}</dd></div>
      <div><dt>PHP socket</dt><dd>{props.report.php.health}</dd></div>
      <div><dt>Webhook delivery</dt><dd>{props.report.webhook.health}</dd></div>
      <Show when={props.report.webhook.urlState}>
        <div><dt>Local webhook URL</dt><dd>{props.report.webhook.urlState}</dd></div>
        <div><dt>Local pending updates</dt><dd>{props.report.webhook.pendingUpdates}</dd></div>
        <div><dt>Webhook observed</dt><dd>{when(props.report.webhook.observedAt)}</dd></div>
      </Show>
      <div title="Time spent processing the last confirmed update, excluding inbox waiting. Resets when the worker restarts.">
        <dt>Last update processing</dt><dd>{props.worker?.lastSuccessMs === undefined ? "Not observed" : `${props.worker.lastSuccessMs} ms`}</dd>
      </div>
      <Show when={props.worker?.lastSuccessAt !== undefined}>
        <div><dt>Update completed</dt><dd>{when(props.worker?.lastSuccessAt)}</dd></div>
      </Show>
      <div><dt>Scheduler</dt><dd>{props.report.scheduler.health}</dd></div>
      <div><dt>Scheduled runs</dt><dd>{props.report.scheduler.enabled == null ? "Unknown" : props.report.scheduler.enabled ? "Enabled" : "Disabled"}</dd></div>
      <SchedulerMetrics scheduler={props.report.scheduler} />
    </dl>
    <h3>Recent PHP errors</h3>
    <Show when={props.report.logs.phpErrorTail} fallback={<p>No readable PHP error log.</p>}>
      {(log) => <pre style={{ "white-space": "pre-wrap", "max-height": "14rem", overflow: "auto" }}>{log()}</pre>}
    </Show>
    <Show when={props.report.logs.cronTail !== undefined}>
      <h3>Recent scheduled output</h3>
      <Show when={props.report.logs.cronTail} fallback={<p>No scheduled output available for this runtime.</p>}>
        {(log) => <pre style={{ "white-space": "pre-wrap", "max-height": "14rem", overflow: "auto" }}>{log()}</pre>}
      </Show>
      <p>Output is retained until the scheduler restarts.</p>
    </Show>
    <Show when={props.report.lifecycle.canChange}>
      <RuntimeControls botId={props.botId} state={props.report.lifecycle.state} refresh={props.refresh} />
      <Show when={typeof props.report.scheduler.enabled === "boolean"}>
        <SchedulerToggle botId={props.botId} enabled={props.report.scheduler.enabled!} refresh={props.refresh} />
      </Show>
    </Show>
    <UpdateControls botId={props.botId} state={props.report.lifecycle.state} />
  </>;
}
