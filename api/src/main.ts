import { draftHandler } from "./draft-http.js";
import { agentAccess, agentDatabase, agentFiles } from "./agent-access.js";
import { readFileSync } from "node:fs";
import { AccessStore } from "./access-store.js";
import { pilotBotIds } from "./pilot-bots.js";
import { OwnerAccess } from "./owner-access.js";
import { ownerHandler } from "./owner-http.js";
import { ownerServer } from "./https-server.js";
import { placementInventory } from "./placement-inventory.js";
import { placementHandler, snapshotPlacement } from "./placement-provider.js";

function required(name: string) {
  const value = process.env[name];
  if (!value) throw new Error("Missing " + name);
  return value;
}

const origin = new URL(required("T4PANEL_ORIGIN"));
if (origin.protocol !== "https:") throw new Error("T4PANEL_ORIGIN requires HTTPS");
const operator = required("T4PANEL_OPERATOR_TOKEN");
const inventoryToken = required("T4PANEL_INVENTORY_TOKEN");
if (!/^[0-9a-f]{64}$/.test(inventoryToken) || inventoryToken === operator) {
  throw new Error("A distinct 64-character hex inventory token is required");
}
const approved = pilotBotIds;
const inventory = placementInventory(new URL(required("T4PANEL_INVENTORY_URL")), inventoryToken);
const store = new AccessStore(required("T4PANEL_ACCESS_DB"));
const agentRoutes = process.env.T4PANEL_AGENT_ROUTES;
const access = new OwnerAccess(inventory, approved, Date.now, store);
const draftRoot = process.env.T4PANEL_DRAFT_ROOT;
const draft = draftRoot ? draftHandler(access, draftRoot, origin.origin) : undefined;
const owner = ownerHandler(access, operator,
  agentRoutes ? agentFiles(agentRoutes) : undefined,
  agentRoutes ? agentAccess(agentRoutes) : undefined,
  agentRoutes ? agentDatabase(agentRoutes) : undefined);
const placement = placementHandler(snapshotPlacement(required("T4PANEL_PLACEMENT_SNAPSHOT")), approved, inventoryToken);
const server = ownerServer({
  cert: readFileSync(required("T4PANEL_TLS_CERT")),
  key: readFileSync(required("T4PANEL_TLS_KEY")),
}, origin, (request) => new URL(request.url).pathname === "/v1/inventory/placement"
  ? placement(request)
  : draft && new URL(request.url).pathname === "/v1/draft" ? draft(request) : owner(request));
server.listen(Number(process.env.T4PANEL_LISTEN_PORT ?? (origin.port || 443)), "127.0.0.1");
