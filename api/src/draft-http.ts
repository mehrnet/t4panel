import { randomUUID } from "node:crypto";
import { DraftConflict, gitDraft } from "./git-draft.js";
import type { OwnerAccess } from "./owner-access.js";

export function draftHandler(access: OwnerAccess, root: string, origin: string) {
  return async (request: Request) => {
    const url = new URL(request.url);
    const bot = url.searchParams.get("botId") ?? "";
    const actor = access.ownerFor(request);
    const id = randomUUID();
    const result = await draftResponse(access, root, origin, request, url, bot, actor)
      .catch(() => ({ status: 503, error: "draft_unavailable" }));
    console.info(JSON.stringify({ component: "owner_api", operation: "draft", actor,
      bot: access.canEnroll(bot) ? bot : null, status: result.status, requestId: id }));
    return Response.json(result, { status: result.status,
      headers: { "Cache-Control": "no-store", "X-Request-ID": id } });
  };
}

async function draftResponse(
  access: OwnerAccess, root: string, origin: string, request: Request, url: URL,
  bot: string, actor: string | null,
) {
  if (!actor) return { status: 401 };
  if (!access.canEnroll(bot)) return { status: 404 };
  if (request.method !== "GET" && request.method !== "POST") return { status: 405 };
  if (request.method === "POST" && (request.headers.get("origin") !== origin ||
      request.headers.get("content-type") !== "application/json")) return { status: 403 };
  const payload = request.method === "POST" ? await request.json().catch(() => null) : null;
  const placement = await access.workspace(new Request(new URL("/t4panel/filemanager", url),
    { headers: request.headers }), bot);
  if (placement.status !== 200) return { status: placement.status };
  if (access.ownerFor(request) !== actor) return { status: 401 };
  const draft = gitDraft(root, bot);
  if (request.method === "GET") {
    const path = url.searchParams.get("path");
    if (path !== null) return { status: 200, ...draft.read(path) };
    const revision = draft.revision();
    return { status: 200, revision, diff: draft.diff(revision) };
  }
  if (!payload || typeof payload.expected !== "string") return { status: 400 };
  const edit = parseEdit(payload);
  if (!edit) return { status: 400 };
  try {
    return { status: 200, revision: draft.apply(payload.expected, edit, actor) };
  } catch (error) {
    return error instanceof DraftConflict ? { status: 409, error: "draft_conflict" }
      : { status: 400, error: "draft_edit_rejected" };
  }
}

function parseEdit(body: Record<string, unknown>) {
  if (body.kind === "discard") return { kind: "discard" as const };
  if (typeof body.path !== "string") return null;
  if (body.kind === "delete") return { kind: body.kind, path: body.path } as const;
  if (body.kind === "rename" && typeof body.to === "string") return { kind: body.kind, path: body.path, to: body.to } as const;
  if ((body.kind === "create" || body.kind === "edit") && typeof body.text === "string") {
    return { kind: body.kind, path: body.path, text: body.text } as const;
  }
  return null;
}
