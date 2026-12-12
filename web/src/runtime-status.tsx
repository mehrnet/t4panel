import { createResource, Show } from "solid-js";
import { freshSession, zoneReport } from "./api";
import { readRuntimeReport } from "./runtime-report";
import { RuntimeStatusView } from "./runtime-status-view";
import { getUpdateStatus } from "./update-control-api";

async function runtimeReport(botId: string) {
  const result = await freshSession(botId);
  if (!result.ok) return undefined;
  const session = result.data;
  const report = await zoneReport(session, `${session.zoneEndpoint}/v1/php/${botId}/runtime`,
    AbortSignal.timeout(15000), (response) => readRuntimeReport(response, botId));
  return report.ok ? report.data : undefined;
}

export function RuntimeStatus(props: { botId: string }) {
  const [status, { refetch }] = createResource(() => props.botId, runtimeReport);
  const [updates, { refetch: refetchUpdates }] = createResource(() => props.botId, async (botId) => {
    const result = await getUpdateStatus(botId);
    return result.ok ? result.data : undefined;
  });
  const worker = () => !updates.loading && updates()?.botId === props.botId ? updates()?.worker : undefined;
  const refresh = () => { void refetch(); void refetchUpdates(); };
  return <section class="panel">
    <div class="panel-head"><h2>Bot health</h2><button type="button" disabled={status.loading} onClick={refresh}>Refresh</button></div>
    <Show when={!status.loading} fallback={<p>Loading bot health…</p>}>
      <Show when={status()} fallback={<p>Bot health is unavailable.</p>}>
        {(report) => <RuntimeStatusView botId={props.botId} report={report()} worker={worker()} refresh={refresh} />}
      </Show>
    </Show>
  </section>;
}
