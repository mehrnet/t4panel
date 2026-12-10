/** Separate, explicitly scoped staging entrypoint; production login remains unchanged. */
import worker from "./browser-worker.js";

const previewOrigin = "https://t4panel-preview.mehrnet.com";
const productionOrigin = "https://t4panel.mehrnet.com";
type Env = Parameters<typeof worker.fetch>[1] & { PREVIEW_BOT_ID?: string };

function requestedBot(request: Request): string | undefined {
  const encoded = request.headers.get("authorization")?.match(/^Basic ([A-Za-z0-9+/]+={0,2})$/i)?.[1];
  if (!encoded) return undefined;
  try { return atob(encoded).split(":", 1)[0]; } catch { return undefined; }
}

export default {
  async fetch(request: Request, env: Env) {
    if (request.headers.get("origin") !== previewOrigin) {
      return Response.json({ error: "origin_denied" }, { status: 403 });
    }
    if (request.method === "POST") {
      const bot = env.PREVIEW_BOT_ID;
      const status = !bot || !/^[1-9][0-9]{0,19}$/.test(bot) ? 503 : requestedBot(request) === bot ? 200 : 401;
      if (status !== 200) return Response.json({ error: status === 401 ? "invalid_credentials" : "preview_unavailable" }, {
        status, headers: { "Access-Control-Allow-Origin": previewOrigin, "Cache-Control": "no-store" },
      });
    }
    const requestHeaders = new Headers(request.headers);
    requestHeaders.set("origin", productionOrigin);
    const response = await worker.fetch(new Request(request, { headers: requestHeaders }), env);
    const headers = new Headers(response.headers);
    headers.set("Access-Control-Allow-Origin", previewOrigin);
    return new Response(response.body, { status: response.status, statusText: response.statusText, headers });
  },
};
