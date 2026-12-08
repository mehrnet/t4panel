import { createResource, Show } from "solid-js";
import { currentSession, freshSession } from "./api";
import { readRuntimeReport } from "./runtime-report";
import { RuntimeStatusView } from "./runtime-status-view";

async function runtimeReport(botId: string) {
  const result = await freshSession(botId);
  if (!result.ok) return undefined;
  const session = result.data;
  try {
    const response = await fetch(`${session.zoneEndpoint}/v1/php/${botId}/runtime`, {
      headers: { Authorization: "Bearer " + session.accessToken }, cache: "no-store",
      redirect: "error", signal: AbortSignal.timeout(15000),
    });
    const report = await readRuntimeReport(response, botId);
    return currentSession()?.botId === botId ? report : undefined;
  } catch { return undefined; }
}

export function RuntimeStatus(props: { botId: string }) {
  const [status, { refetch }] = createResource(() => props.botId, runtimeReport);
  return <section class="panel">
    <div class="panel-head"><h2>Bot health</h2><button type="button" disabled={status.loading} onClick={() => void refetch()}>Refresh</button></div>
    <Show when={!status.loading} fallback={<p>Loading bot health…</p>}>
      <Show when={status()} fallback={<p>Bot health is unavailable.</p>}>
        {(report) => <RuntimeStatusView botId={props.botId} report={report()} refresh={() => void refetch()} />}
      </Show>
    </Show>
  </section>;
}
