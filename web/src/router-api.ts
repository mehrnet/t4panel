import { freshSession, zoneRequest, type Result } from "./api";

export type RouterPolicy = { blocked_paths: string[]; revision: string; applied: boolean };

export async function getRouterPolicy(botId: string): Promise<Result<RouterPolicy>> {
  const session = await freshSession(botId);
  if (!session.ok) return session;
  return zoneRequest<RouterPolicy>(session.data, `${session.data.zoneEndpoint}/v1/router/${botId}/policy`, {
    headers: { Authorization: "Bearer " + session.data.accessToken },
  });
}

export async function saveRouterPolicy(
  botId: string, revision: string, blocked_paths: string[],
): Promise<Result<RouterPolicy>> {
  const session = await freshSession(botId);
  if (!session.ok) return session;
  return zoneRequest<RouterPolicy>(session.data, `${session.data.zoneEndpoint}/v1/router/${botId}/policy`, {
    method: "PUT",
    headers: {
      Authorization: "Bearer " + session.data.accessToken,
      "Content-Type": "application/json",
      "If-Match": `"${revision}"`,
    },
    body: JSON.stringify({ blocked_paths }),
  });
}
