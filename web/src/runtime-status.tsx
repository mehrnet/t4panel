import { createResource, createSignal, Show } from "solid-js";
import { freshSession, setBotLifecycle } from "./api";

type Report = { lifecycle: { state: string; canChange: boolean }; php: { health: string }; webhook: { health: string }; scheduler: { health: string; activity?: string; lastStart?: number | null; lastFinish?: number | null; exitCode?: number | null; attempts?: number; succeeded?: number; failed?: number; skippedOrExit75?: number; overlapSkips?: number; interrupted?: number }; logs: { phpErrorTail: string | null } };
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
  const [busy, setBusy] = createSignal(false);
  const [message, setMessage] = createSignal("");
  async function change(action: "start" | "stop") {
    setBusy(true); setMessage("");
    const result = await setBotLifecycle(props.botId, action);
    setBusy(false);
    if (!result.ok) {
      setMessage(result.status === 409 ? "The bot remains fenced while active work drains." : "Could not change bot state.");
      void refetch();
      return;
    }
    setMessage(action === "stop" ? "Bot stopped. PHP, scheduled runs, and its public route are fenced; Telegram's webhook registration is unchanged." : "Bot started.");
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
              <div><dt>Tracking interrupted by restart</dt><dd>{report().scheduler.interrupted}</dd></div>
            </Show>
          </Show>
        </dl><h3>Recent PHP errors</h3><Show when={report().logs.phpErrorTail} fallback={<p>No readable PHP error log.</p>}>
          {(log) => <pre style={{ "white-space": "pre-wrap", "max-height": "14rem", overflow: "auto" }}>{log()}</pre>}
        </Show>
        <Show when={report().lifecycle.canChange}>
          <div class="runtime-controls">
            <Show when={report().lifecycle.state === "running" || report().lifecycle.state === "unknown"}>
              <button type="button" disabled={busy()} onClick={() => void change("stop")}>Stop bot</button>
            </Show>
            <Show when={report().lifecycle.state === "stopped" || report().lifecycle.state === "unknown"}>
              <button type="button" disabled={busy()} onClick={() => void change("start")}>Start bot</button>
            </Show>
            <Show when={report().lifecycle.state === "starting" || report().lifecycle.state === "stopping"}>
              <p role="status">Bot is {report().lifecycle.state}; refresh health to check progress.</p>
            </Show>
            <Show when={message()}><p role="status">{message()}</p></Show>
          </div>
        </Show></>}
      </Show>
    </Show>
  </section>;
}
