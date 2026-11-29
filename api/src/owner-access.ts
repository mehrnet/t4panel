import { AccessStore } from "./access-store.js";
import { resolveWorkspace } from "./workspace.js";

export interface Placement {
  zoneId: string;
  confirmedAt: number;
}

export interface PlacementInventory {
  lookup(botId: string): Promise<Placement | null>;
}

const sessionCookie = "__Host-t4panel";
const sessionLifetime = 30 * 60 * 1000;
const placementLifetime = 5 * 60 * 1000;

export class OwnerAccess {
  constructor(
    private readonly inventory: PlacementInventory,
    private readonly approvedBotIds: ReadonlySet<string>,
    private readonly now = Date.now,
    private readonly store = new AccessStore(),
  ) {}

  canEnroll(botId: string) { return this.approvedBotIds.has(botId); }

  // Call only after an operator has verified ownership and authenticated the owner.
  enrollVerifiedOwner(ownerId: string, botId: string) {
    if (!ownerId || !this.approvedBotIds.has(botId)) throw new Error("invalid enrollment");
    return this.store.enroll(ownerId, botId, this.now());
  }

  revokeGrant(ownerId: string, botId: string) {
    this.store.revoke(ownerId, botId);
  }

  redeemLogin(code: string) {
    const ownerId = this.store.redeemCode(code, this.now());
    return ownerId && this.store.bots(ownerId).length ? this.issueSession(ownerId) : null;
  }

  signInBot(botId: string, password: string) {
    if (!this.canEnroll(botId) || !/^[a-f0-9]{64}$/.test(password)) return null;
    const token = this.store.authenticateBot(botId, password, this.now(), sessionLifetime);
    return token ? this.cookie(token) : null;
  }

  botSession(request: Request) {
    const owner = this.ownerFor(request);
    if (!owner?.startsWith("bot:")) return null;
    const botId = owner.slice(4);
    return this.canEnroll(botId) && this.store.hasGrant(owner, botId) ? botId : null;
  }

  // Call only with an identity from trusted authentication.
  issueSession(ownerId: string) {
    if (!this.store.bots(ownerId).length) throw new Error("owner has no active grants");
    const token = this.store.createSession(ownerId, this.now(), sessionLifetime);
    return this.cookie(token);
  }

  private cookie(token: string) {
    return `${sessionCookie}=${token}; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=${sessionLifetime / 1000}`;
  }

  botPicker(request: Request) {
    const ownerId = this.ownerFor(request);
    if (!ownerId) return { status: 401 } as const;
    return {
      status: 200,
      botIds: this.store.bots(ownerId),
    } as const;
  }

  async workspace(request: Request, botId: string) {
    const ownerId = this.ownerFor(request);
    if (!ownerId) return { status: 401 } as const;
    if (!this.store.hasGrant(ownerId, botId)) return { status: 404 } as const;
    const placement = await this.inventory.lookup(botId).catch(() => null);
    if (this.ownerFor(request) !== ownerId) return { status: 401 } as const;
    if (!this.store.hasGrant(ownerId, botId)) return { status: 404 } as const;
    const now = this.now();
    if (!placement?.zoneId || !Number.isFinite(placement.confirmedAt)
        || placement.confirmedAt > now || now - placement.confirmedAt >= placementLifetime) {
      return { status: 503, error: "placement_unavailable" } as const;
    }
    return resolveWorkspace(
      { ownerId, grants: [{ botId, zoneId: placement.zoneId }] },
      botId,
      new URL(request.url).pathname,
    );
  }

  ownerFor(request: Request) {
    const prefix = sessionCookie + "=";
    const cookies = request.headers.get("cookie")?.split(";").map((cookie) => cookie.trim());
    const matches = cookies?.filter((cookie) => cookie.startsWith(prefix));
    if (matches?.length !== 1) return null;
    const token = matches[0]?.slice(prefix.length) ?? "";
    return /^[0-9a-f]{64}$/.test(token) ? this.store.sessionOwner(token, this.now()) : null;
  }
}
