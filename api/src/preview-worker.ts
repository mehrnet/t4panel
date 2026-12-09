/** Separate, explicitly scoped staging entrypoint; production login remains unchanged. */
import worker from "./browser-worker.js";

const previewOrigin = "https://t4panel-preview.mehrnet.com";
const productionOrigin = "https://t4panel.mehrnet.com";
type Env = Parameters<typeof worker.fetch>[1];

export default {
  async fetch(request: Request, env: Env) {
    if (request.headers.get("origin") !== previewOrigin) {
      return Response.json({ error: "origin_denied" }, { status: 403 });
    }
    const requestHeaders = new Headers(request.headers);
    requestHeaders.set("origin", productionOrigin);
    const response = await worker.fetch(new Request(request, { headers: requestHeaders }), env);
    const headers = new Headers(response.headers);
    headers.set("Access-Control-Allow-Origin", previewOrigin);
    return new Response(response.body, { status: response.status, statusText: response.statusText, headers });
  },
};
