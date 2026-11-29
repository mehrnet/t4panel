import type { ReadView } from "./agent-access.js";
import { createHash, randomUUID, timingSafeEqual } from "node:crypto";
import { routes } from "./workspace.js";
import type { OwnerAccess } from "./owner-access.js";

const noCache = { "Cache-Control": "no-store" };
const tokenPattern = /^[0-9a-f]{64}$/;
const digest = (value: string) => createHash("sha256").update(value).digest();

export function bearerMatches(request: Request, expected: string) {
  const token = request.headers.get("authorization")?.match(/^Bearer ([0-9a-f]{64})$/)?.[1];
  return !!token && timingSafeEqual(digest(token), digest(expected));
}

function respond(status: number, body: object, headers: HeadersInit = noCache) {
  return Response.json(body, { status, headers });
}

export function ownerHandler(
  access: OwnerAccess,
  operatorToken: string,
  readFiles?: (bot: string, zone: string, path: string | null, requestId: string) => Promise<Response | null>,
  checkRead?: (bot: string, zone: string, view: ReadView, requestId: string) => Promise<boolean>,
  readDatabase?: (bot: string, zone: string, params: URLSearchParams, requestId: string) => Promise<Response | null>,
) {
  if (!tokenPattern.test(operatorToken)) throw new Error("invalid operator token");
  return auditedHandler(access, operatorToken, handle);

  async function handle(request: Request, requestId: string) {
    const url = new URL(request.url);
    const token = request.headers.get("authorization")?.match(/^Bearer ([0-9a-f]{64})$/)?.[1];
    if (url.pathname === "/v1/operator/grant") {
      if (!bearerMatches(request, operatorToken)) return respond(401, { error: "unauthorized" });
      return changeGrant(access, request, url);
    }
    if (url.pathname === "/v1/bot-session") return botSessionResponse(access, request);
    if (url.pathname === "/v1/session" && request.method === "POST") {
      const cookie = token ? access.redeemLogin(token) : null;
      return cookie ? respond(200, { ok: true }, { ...noCache, "Set-Cookie": cookie })
        : respond(401, { error: "invalid_login_code" });
    }
    if (url.pathname === "/v1/bots" && request.method === "GET") {
      const result = access.botPicker(request);
      return respond(result.status, result);
    }
    if (request.method === "GET" && Object.values(routes).some((route) => route === url.pathname)) {
      const result = await access.workspace(request, url.searchParams.get("botId") ?? "");
      if (result.status === 200 && result.view === "files" && readFiles) {
        return proxyRead(access, request, result,
          readFiles(result.botId, result.zoneId, url.searchParams.get("path"), requestId), "file");
      }
      if (result.status === 200 && result.view === "database" && readDatabase) {
        return proxyRead(access, request, result,
          readDatabase(result.botId, result.zoneId, url.searchParams, requestId), "database");
      }
      if (checkRead && result.status === 200 && result.view !== "overview"
          && !await checkRead(result.botId, result.zoneId, result.view, requestId).catch(() => false)) {
        return respond(503, { error: "agent_unavailable" });
      }
      return respond(result.status, result);
    }
    return respond(404, { error: "not_found" });
  }
}

function botSessionResponse(access: OwnerAccess, request: Request) {
  if (request.method === "GET") {
    const botId = access.botSession(request);
    return botId ? respond(200, { botId }) : respond(401, { error: "unauthorized" });
  }
  if (request.method !== "POST") return respond(405, { error: "method_not_allowed" });
  const basic = request.headers.get("authorization")?.match(/^Basic ([A-Za-z0-9+/]{86,116}={0,2})$/i)?.[1];
  const credentials = basic && Buffer.from(basic, "base64").toString("utf8").match(/^([1-9][0-9]{0,19}):([a-f0-9]{64})$/);
  const [, username, password] = credentials || [];
  const cookie = username && password ? access.signInBot(username, password) : null;
  return cookie ? respond(200, { ok: true }, { ...noCache, "Set-Cookie": cookie })
    : respond(401, { error: "invalid_credentials" });
}

function changeGrant(access: OwnerAccess, request: Request, url: URL) {
  const owner = url.searchParams.get("owner") ?? "";
  const bot = url.searchParams.get("botId") ?? "";
  if (!/^[A-Za-z0-9_-]{1,128}$/.test(owner) || !/^[1-9][0-9]{0,19}$/.test(bot) || !access.canEnroll(bot)) {
    return respond(400, { error: "invalid_grant" });
  }
  if (request.method === "DELETE") {
    access.revokeGrant(owner, bot);
    return respond(200, { ok: true });
  }
  if (request.method === "POST") {
    const code = access.enrollVerifiedOwner(owner, bot);
    return respond(201, { code });
  }
  return respond(405, { error: "method_not_allowed" });
}

async function proxyRead(
  access: OwnerAccess, request: Request, placement: { botId: string; zoneId: string },
  upstreamRequest: Promise<Response | null>, resource: "file" | "database",
) {
  const upstream = await upstreamRequest.catch(() => null);
  const payload = await readPayload(upstream).catch(() => null);
  const current = await access.workspace(request, placement.botId);
  if (current.status !== 200) return respond(current.status, current);
  if (current.zoneId !== placement.zoneId) return respond(503, { error: "placement_changed" });
  if (payload) return respond(200, payload);
  if (upstream?.status === 404) return respond(404, { error: resource + "_unavailable" });
  if (resource === "database" && upstream?.status === 400) return respond(400, { error: "invalid_database_query" });
  if (resource === "database" && upstream?.status === 422) return respond(422, { error: "table_not_browsable" });
  return respond(503, { error: "agent_unavailable" });
}

async function readPayload(response: Response | null) {
  if (!response?.body) return null;
  if (response.status !== 200) {
    await response.body.cancel();
    return null;
  }
  const reader = response.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.length;
      if (size > 400_000) {
        await reader.cancel();
        return null;
      }
      chunks.push(value);
    }
    const body: unknown = JSON.parse(Buffer.concat(chunks).toString("utf8"));
    return body && typeof body === "object" ? body : null;
  } finally {
    reader.releaseLock();
  }
}

function auditOperation(path: string, method: string) {
  if (path === "/v1/operator/grant") return method === "DELETE" ? "revoke" : "enroll";
  if (path === "/v1/session" || path === "/v1/bot-session") return "session";
  if (path === "/v1/bots") return "picker";
  if (path === routes.overview) return "overview";
  if (path === routes.files) return "files";
  if (path === routes.database) return "database";
  return null;
}

function auditedHandler(access: OwnerAccess, operatorToken: string,
  handle: (request: Request, id: string) => Promise<Response>,
) {
  return async (request: Request) => {
    const requestId = randomUUID();
    const url = new URL(request.url);
    const operation = auditOperation(url.pathname, request.method);
    const owner = access.ownerFor(request);
    const bot = url.searchParams.get("botId") ?? "";
    let status = 500;
    try {
      const response = await handle(request, requestId);
      status = response.status;
      response.headers.set("X-Request-ID", requestId);
      return response;
    } finally {
      if (operation) console.info(JSON.stringify({
        component: "owner_api", timestamp: new Date().toISOString(), requestId, operation, status,
        actor: url.pathname === "/v1/operator/grant"
          ? (bearerMatches(request, operatorToken) ? "operator" : null) : owner,
        bot: /^[1-9][0-9]{0,19}$/.test(bot) ? bot : null,
      }));
    }
  };

}
