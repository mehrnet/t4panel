import { createResource, Show } from "solid-js";
import { freshSession } from "./api";
import { RuntimeStatusView, type Report } from "./runtime-status-view";

async function runtimeReport(botId: string) {
  const result = await freshSession(botId);
  if (!result.ok) return undefined;
  const session = result.data;
  try {
    const response = await fetch(`${session.zoneEndpoint}/v1/php/${botId}/runtime`, {
      headers: { Authorization: "Bearer " + session.accessToken }, cache: "no-store",
      redirect: "error", signal: AbortSignal.timeout(15000),
    });
    return response.ok ? await response.json() as Report : undefined;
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
