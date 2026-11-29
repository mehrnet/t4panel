import { routes, type WorkspaceView } from "@t4panel/contracts";

export { routes };
export type { WorkspaceView };

export interface BotGrant {
  readonly botId: string;
  readonly zoneId: string;
}

export interface OwnerSession {
  readonly ownerId: string;
  readonly grants: readonly BotGrant[];
}

// Called with a session populated by trusted authentication and ownership lookup.
export function resolveWorkspace(
  session: OwnerSession | null,
  botId: string,
  pathname: string,
) {
  if (!session) return { status: 401 } as const;
  const view = (Object.keys(routes) as WorkspaceView[])
    .find((key) => routes[key] === pathname);
  const grant = session.grants.find((item) => item.botId === botId);
  if (!view || !grant) return { status: 404 } as const;
  return { status: 200, view, botId, zoneId: grant.zoneId, routes } as const;
}
