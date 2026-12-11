import { freshSession, type Result } from "./api";
import { request } from "./http";

export type GitPreview = { state: "ready"; text: string } | { state: "binary" | "too_large" };
const record = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);

function decode(value: unknown, botId: string, commit: string, path: string): GitPreview | undefined {
  if (!record(value) || value.botId !== botId || value.commit !== commit || value.path !== path) return;
  if ((value.state === "binary" || value.state === "too_large") && value.content === null) return { state: value.state };
  if (value.state !== "ready" || typeof value.content !== "string" || value.content.length > 87_384
      || !/^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/.test(value.content)) return;
  try {
    const bytes = Uint8Array.from(atob(value.content), (char) => char.charCodeAt(0));
    if (bytes.length > 65_536 || bytes.includes(0)) return;
    return { state: "ready", text: new TextDecoder("utf-8", { fatal: true }).decode(bytes) };
  } catch { return; }
}

export async function getGitPreview(botId: string, commit: string, path: string, signal: AbortSignal): Promise<Result<GitPreview>> {
  if (!/^[1-9][0-9]{0,19}$/.test(botId) || !/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(commit)
      || !path || new TextEncoder().encode(path).length > 4096 || /[\u0000-\u001f\u007f-\u009f]/.test(path)
      || path.split("/").some((part) => !part || part === "." || part === "..")) return { ok: false, status: 400 };
  const session = await freshSession(botId);
  if (!session.ok) return session;
  if (session.data.botId !== botId) return { ok: false, status: 401 };
  const response = await request<unknown>(`${session.data.zoneEndpoint}/v1/git/${botId}/preview`, {
    method: "POST", headers: { Authorization: "Bearer " + session.data.accessToken, "Content-Type": "application/json" },
    body: JSON.stringify({ commit, path }), signal: AbortSignal.any([signal, AbortSignal.timeout(25_000)]),
  });
  if (!response.ok) return response;
  const data = decode(response.data, botId, commit, path);
  return data ? { ok: true, data } : { ok: false, status: 502 };
}
