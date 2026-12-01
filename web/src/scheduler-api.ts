import { freshSession, type Result, type ZoneSession } from "./api";
import { request } from "./http";

type SchedulerResponse = {
  botId: string; enabled: boolean; pendingDrain: boolean; applied: boolean; phpVersion?: string;
};
type SchedulerResult = Result<SchedulerResponse> | Extract<Result<ZoneSession>, { ok: false }>;

export async function setBotScheduler(botId: string, enabled: boolean): Promise<SchedulerResult> {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return request<SchedulerResponse>(
    `${active.zoneEndpoint}/v1/php/${botId}/scheduler`, {
      method: "PUT", headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }), signal: AbortSignal.timeout(45000),
    });
}
