import type { Result } from "./api";

export async function request<T>(url: string, init?: RequestInit): Promise<Result<T>> {
  try {
    const response = await fetch(url, {
      credentials: "omit", cache: "no-store", redirect: "error", ...init,
    });
    if (!response.ok) {
      const data: unknown = await response.json().catch(() => null);
      const error = data && typeof data === "object" && "error" in data && typeof data.error === "string"
        ? data.error : undefined;
      return { ok: false, status: response.status, error };
    }
    return { ok: true, data: await response.json() as T };
  } catch {
    return { ok: false, status: 0 };
  }
}
