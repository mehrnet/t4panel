import { freshSession } from "./api";
import { request } from "./http";

export async function setBotScheduler(botId: string, enabled: boolean) {
  const session = await freshSession(botId); if (!session.ok) return session; const active = session.data;
  return request<{ botId: string; enabled: boolean; pendingDrain: boolean; applied: boolean; phpVersion?: string }>(
    `${active.zoneEndpoint}/v1/php/${botId}/scheduler`, {
      method: "PUT", headers: { Authorization: "Bearer " + active.accessToken, "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }), signal: AbortSignal.timeout(45000),
    });
}
