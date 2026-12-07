import { freshSession, type Result } from "./api";
import { request } from "./http";

export type Commit = { id: string; committedAt: number; author: string; subject: string };
export type History = { botId: string; state: "ready" | "no_head" | "not_repository"; commits: Commit[]; nextCursor: string | null; truncated: boolean };
const hash = (value: unknown): value is string => typeof value === "string" && /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(value);
const cursor = (value: unknown): value is string => typeof value === "string"
  && /^(?:[0-9a-f]{40}|[0-9a-f]{64}):(0|[1-9][0-9]{0,5})$/.test(value)
  && Number(value.split(":")[1]) <= 100_000;
const record = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);

function valid(value: unknown, botId: string): value is History {
  if (!record(value) || value.botId !== botId || typeof value.state !== "string"
      || !["ready", "no_head", "not_repository"].includes(value.state)
      || !Array.isArray(value.commits) || value.commits.length > 50
      || !(value.nextCursor === null || cursor(value.nextCursor)) || typeof value.truncated !== "boolean") return false;
  if (value.truncated && value.nextCursor !== null) return false;
  if ((value.truncated || value.nextCursor !== null) && value.commits.length !== 50) return false;
  if (value.state !== "ready" && (value.commits.length !== 0 || value.nextCursor !== null || value.truncated)) return false;
  return value.commits.every((item: unknown) => record(item) && hash(item.id)
    && typeof item.committedAt === "number" && Number.isSafeInteger(item.committedAt)
    && item.committedAt >= 0 && item.committedAt <= 8_640_000_000
    && typeof item.author === "string" && Array.from(item.author).length <= 256
    && typeof item.subject === "string" && Array.from(item.subject).length <= 1024);
}

export async function getGitHistory(botId: string, next: string | null, signal: AbortSignal): Promise<Result<History>> {
  if (!/^[1-9][0-9]{0,19}$/.test(botId) || (next !== null && !cursor(next))) return { ok: false, status: 400 };
  const session = await freshSession(botId);
  if (!session.ok) return session;
  if (session.data.botId !== botId) return { ok: false, status: 401 };
  const query = next === null ? "" : "?" + new URLSearchParams({ cursor: next });
  const response = await request<unknown>(`${session.data.zoneEndpoint}/v1/git/${botId}/history${query}`, {
    headers: { Authorization: "Bearer " + session.data.accessToken }, signal: AbortSignal.any([signal, AbortSignal.timeout(25_000)]),
  });
  if (!response.ok) return response;
  return valid(response.data, botId) ? { ok: true, data: response.data } : { ok: false, status: 502 };
}
