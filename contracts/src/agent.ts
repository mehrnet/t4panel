export type AgentMessage =
  | { version: 1; kind: "capabilities_request" }
  | { version: 1; kind: "capabilities"; readOnly: true }
  | { version: 1; kind: "workspace_read"; botId: string; view: "files" | "tables"; limit: number; cursor?: string }
  | { version: 1; kind: "workspace_page"; names: string[]; nextCursor?: string }
  | { version: 1; kind: "error"; code: "unsupported_version" | "invalid_request" | "not_found" | "unavailable" };

function hasOnly(value: object, keys: string[]) {
  return Object.keys(value).every((key) => keys.includes(key));
}

function cursor(value: unknown) {
  return typeof value === "string" && /^[A-Za-z0-9_-]{1,512}$/.test(value);
}

export function isAgentMessage(value: unknown): value is AgentMessage {
  if (!value || typeof value !== "object" || !("version" in value) || value.version !== 1) return false;
  const message = value as Record<string, unknown>;
  const fields = (...keys: string[]) => hasOnly(value, ["version", "kind", ...keys]);
  switch (message.kind) {
    case "capabilities_request":
      return fields();
    case "capabilities":
      return fields("readOnly") && message.readOnly === true;
    case "workspace_read":
      return fields("botId", "view", "limit", "cursor")
        && typeof message.botId === "string" && /^[1-9][0-9]{0,19}$/.test(message.botId)
        && (message.view === "files" || message.view === "tables")
        && typeof message.limit === "number" && Number.isInteger(message.limit)
        && message.limit >= 1 && message.limit <= 100
        && (!Object.hasOwn(message, "cursor") || cursor(message.cursor));
    case "workspace_page":
      return fields("names", "nextCursor") && Array.isArray(message.names)
        && message.names.length <= 100 && message.names.every((name) => typeof name === "string" && name.length > 0)
        && (!Object.hasOwn(message, "nextCursor") || cursor(message.nextCursor));
    case "error":
      return fields("code") && ["unsupported_version", "invalid_request", "not_found", "unavailable"].includes(message.code as string);
    default:
      return false;
  }
}
