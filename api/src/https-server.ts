import { createServer, type ServerOptions } from "node:https";

export function ownerServer(
  tls: ServerOptions,
  origin: URL,
  handler: (request: Request) => Promise<Response>,
) {
  return createServer({ ...tls, headersTimeout: 5000, requestTimeout: 5000 }, async (incoming, outgoing) => {
    try {
      const target = incoming.url ?? "";
      if (!target.startsWith("/") || target.startsWith("//") || target.includes("\\")) {
        outgoing.writeHead(400).end();
        return;
      }
      const url = new URL(target, origin);
      const length = Number(incoming.headers["content-length"] ?? 0);
      const acceptsBody = incoming.method === "POST" && url.pathname === "/v1/draft";
      if (incoming.headers["transfer-encoding"] || !Number.isSafeInteger(length) ||
          length < 0 || length > 400_000 || (length !== 0 && !acceptsBody)) {
        outgoing.writeHead(400).end();
        return;
      }
      const chunks: Buffer[] = [];
      for await (const chunk of incoming) chunks.push(chunk);
      const headers = new Headers();
      for (const [key, value] of Object.entries(incoming.headers)) {
        if (value !== undefined) headers.set(key, Array.isArray(value) ? value.join("; ") : value);
      }
      const response = await handler(new Request(url, { method: incoming.method, headers,
        ...(length ? { body: Buffer.concat(chunks).toString("utf8") } : {}) }));
      const body = Buffer.from(await response.arrayBuffer());
      outgoing.writeHead(response.status, Object.fromEntries(response.headers)).end(body);
    } catch {
      outgoing.writeHead(500, { "Cache-Control": "no-store" }).end();
    }
  });
}
