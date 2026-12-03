/** Isolated ownership CAS primitive; it does not fence any zone or update placements. */
type Row = { bot: string; owner_zone: string; epoch: number; phase: string;
  target_zone: string | null; operation_id: string | null; last_operation_id: string | null };
export interface OwnershipDatabase {
  prepare(query: string): { bind(...params: (string | number)[]): { first<T>(): Promise<T | null> } };
}
const columns = "bot, owner_zone, epoch, phase, target_zone, operation_id, last_operation_id";

function identity(bot: string, zone: string, epoch: number) {
  if (!/^[1-9][0-9]{0,19}$/.test(bot) || !/^[a-z0-9][a-z0-9-]{0,62}$/.test(zone)
      || !Number.isSafeInteger(epoch) || epoch < 1 || epoch >= Number.MAX_SAFE_INTEGER) {
    throw new Error("Invalid ownership identity");
  }
}
function operation(id: string) {
  if (!/^[0-9a-f]{32}$/.test(id)) throw new Error("Invalid ownership operation");
}

export async function beginFence(db: OwnershipDatabase, bot: string, owner: string,
  target: string, epoch: number, id: string): Promise<Row | null> {
  identity(bot, owner, epoch); identity(bot, target, epoch); operation(id);
  if (owner === target) throw new Error("Target is already the owner");
  if (epoch >= Number.MAX_SAFE_INTEGER - 1) throw new Error("Ownership epoch exhausted");
  return db.prepare(`UPDATE runtime_ownership_candidate
    SET phase='fencing', target_zone=?, operation_id=?, epoch=epoch+1
    WHERE bot=? AND owner_zone=? AND epoch=? AND phase='active'
      AND (last_operation_id IS NULL OR last_operation_id<>?) RETURNING ${columns}`)
    .bind(target, id, bot, owner, epoch, id).first<Row>();
}

export async function confirmFence(db: OwnershipDatabase, bot: string, owner: string,
  target: string, epoch: number, id: string): Promise<Row | null> {
  identity(bot, owner, epoch); identity(bot, target, epoch); operation(id);
  if (owner === target) throw new Error("Target is already the owner");
  return db.prepare(`UPDATE runtime_ownership_candidate SET phase='fenced'
    WHERE bot=? AND owner_zone=? AND target_zone=? AND epoch=?
      AND operation_id=? AND phase='fencing' RETURNING ${columns}`)
    .bind(bot, owner, target, epoch, id).first<Row>();
}

export async function activateTarget(db: OwnershipDatabase, bot: string, owner: string,
  target: string, epoch: number, id: string): Promise<Row | null> {
  identity(bot, owner, epoch); identity(bot, target, epoch); operation(id);
  if (owner === target) throw new Error("Target is already the owner");
  return db.prepare(`UPDATE runtime_ownership_candidate
    SET owner_zone=target_zone, phase='active', target_zone=NULL, last_operation_id=operation_id,
        operation_id=NULL, epoch=epoch+1
    WHERE bot=? AND owner_zone=? AND target_zone=? AND epoch=?
      AND operation_id=? AND phase='fenced' RETURNING ${columns}`)
    .bind(bot, owner, target, epoch, id).first<Row>();
}

export async function abortFence(db: OwnershipDatabase, bot: string, owner: string,
  target: string, epoch: number, id: string): Promise<Row | null> {
  identity(bot, owner, epoch); identity(bot, target, epoch); operation(id);
  if (owner === target) throw new Error("Target is already the owner");
  return db.prepare(`UPDATE runtime_ownership_candidate
    SET phase='active', target_zone=NULL, last_operation_id=operation_id,
        operation_id=NULL, epoch=epoch+1
    WHERE bot=? AND owner_zone=? AND target_zone=? AND epoch=?
      AND operation_id=? AND phase='fenced' RETURNING ${columns}`)
    .bind(bot, owner, target, epoch, id).first<Row>();
}

export async function readOwnership(db: OwnershipDatabase, bot: string): Promise<Row | null> {
  if (!/^[1-9][0-9]{0,19}$/.test(bot)) throw new Error("Invalid bot identity");
  return db.prepare(`SELECT ${columns} FROM runtime_ownership_candidate WHERE bot=?`)
    .bind(bot).first<Row>();
}
