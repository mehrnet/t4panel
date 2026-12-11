import { freshSession, type Result } from "./api";
import { request } from "./http";

export type GitChange = { path: string; index: string; worktree: string };
export type GitChanges = { botId: string; state: "ready" | "not_repository"; changes: GitChange[]; truncated: boolean };
const record = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);

function validChange(item: unknown): item is GitChange {
  if (!record(item) || typeof item.path !== "string" || !item.path || item.path.startsWith("/")
      || item.path.includes("\0") || new TextEncoder().encode(item.path).length > 4096
      || typeof item.index !== "string" || typeof item.worktree !== "string") return false;
  const path = item.path.endsWith("/") ? item.path.slice(0, -1) : item.path;
  if (path.split("/").some((part) => !part || part === "." || part === "..")) return false;
  const pair = item.index + item.worktree;
  return pair === "??" || (/^[ MADRCUT]{2}$/.test(pair) && pair !== "  ");
}

function valid(value: unknown, botId: string): value is GitChanges {
  if (!record(value) || value.botId !== botId || typeof value.state !== "string"
      || !["ready", "not_repository"].includes(value.state)
      || !Array.isArray(value.changes) || value.changes.length > 500 || typeof value.truncated !== "boolean") return false;
  if (value.state === "not_repository" && (value.changes.length !== 0 || value.truncated)) return false;
  return value.changes.every(validChange);
}

export async function getGitChanges(botId: string, signal: AbortSignal): Promise<Result<GitChanges>> {
  if (!/^[1-9][0-9]{0,19}$/.test(botId)) return { ok: false, status: 400 };
  const session = await freshSession(botId);
  if (!session.ok) return session;
  if (session.data.botId !== botId) return { ok: false, status: 401 };
  const response = await request<unknown>(`${session.data.zoneEndpoint}/v1/git/${botId}/changes`, {
    headers: { Authorization: "Bearer " + session.data.accessToken }, signal: AbortSignal.any([signal, AbortSignal.timeout(25_000)]),
  });
  if (!response.ok) return response;
  return valid(response.data, botId) ? { ok: true, data: response.data } : { ok: false, status: 502 };
}
