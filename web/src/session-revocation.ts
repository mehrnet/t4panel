import { freshSession, type Result, type ZoneSession } from "./api";
import { request } from "./http";

export async function revokeSessions(botId: string): Promise<{
  result: Result<{ ok: true }>;
  session?: ZoneSession;
}> {
  const current = await freshSession(botId);
  if (!current.ok) return { result: current };
  const session = current.data;
  const result = await request<{ ok: true }>(session.zoneEndpoint + "/v1/session/revoke", {
    method: "POST", headers: { Authorization: "Bearer " + session.accessToken },
    signal: AbortSignal.timeout(8000),
  });
  if (result.ok && (!result.data || result.data.ok !== true)) return { result: { ok: false, status: 502 }, session };
  return { result, session };
}
