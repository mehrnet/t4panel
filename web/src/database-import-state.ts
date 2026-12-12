import { createEffect, createSignal, on } from "solid-js";
import { importTable } from "./api";
import { writeOutcomeUnknown, writeOutcomeWarning } from "./database-write";
import { createTrackedOperation } from "./tracked-operation";
import { submitTrackedImport } from "./tracked-write-api";
import { trackedWriteAvailability } from "./tracked-write-availability";

export type ImportProps = { botId: string; table: string; onExpired: () => void; onApplied: () => void };

function importError(status: number) {
  return status === 409 ? "Import failed. Existing rows or constraints may conflict. Transactional changes were rolled back; triggers may have other effects."
    : status === 412 ? "The export's column types or settings differ from this table. Import was not applied."
    : status === 413 ? "The upload exceeds the server's request size limit. Choose a smaller export."
    : status === 400 ? "The export is incomplete, altered, from an older format, or incompatible with this table."
    : "Import could not be completed. If it timed out, check the table before retrying.";
}

export class DatabaseImportState {
  private readonly content = createSignal("");
  private readonly count = createSignal<number>();
  private readonly notice = createSignal("");
  private readonly working = createSignal(false);
  private readonly tracking: ReturnType<typeof trackedWriteAvailability>;
  readonly sql = this.content[0];
  readonly rows = this.count[0];
  readonly message = this.notice[0];
  readonly busy = this.working[0];
  readonly tracker: ReturnType<typeof createTrackedOperation<{ bot: string; table: string; rows: number }>>;

  constructor(private readonly props: ImportProps, private readonly close: () => void) {
    this.tracking = trackedWriteAvailability(() => props.botId, "import");
    this.tracker = createTrackedOperation({
      label: "import", error: this.notice[1], expired: props.onExpired,
      started: () => this.working[1](true), finished: () => this.working[1](false),
      complete: (context: { bot: string; table: string; rows: number }, affected) => {
        if (context.bot !== props.botId || context.table !== props.table) return;
        if (context.rows !== affected) { this.notice[1]("An unexpected row count was reported. Inspect the table before retrying."); return; }
        this.notice[1](`Inserted ${affected} row(s).`); this.content[1](""); this.count[1](undefined); props.onApplied();
      },
    });
    createEffect(on(() => [props.botId, props.table], () => { this.reset(); this.close(); }, { defer: true }));
  }

  reset() { this.tracker.clear(); this.content[1](""); this.count[1](undefined); this.notice[1](""); }
  dismiss() { if (!this.busy()) { this.reset(); this.close(); } }

  async upload(file?: File) {
    const table = this.props.table, bot = this.props.botId;
    this.content[1](""); this.count[1](undefined); this.notice[1]("");
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".sql") || file.size > 16 * 1024 * 1024) { this.notice[1]("Choose a .sql file no larger than 16 MiB."); return; }
    this.working[1](true);
    try { const text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer()); if (this.props.table === table && this.props.botId === bot) this.content[1](text); }
    catch { if (this.props.table === table && this.props.botId === bot) this.notice[1]("The file could not be read as UTF-8."); }
    finally { this.working[1](false); }
  }

  async run(apply: boolean) {
    const table = this.props.table, bot = this.props.botId;
    if (!this.sql() || this.busy() || this.tracker.operation() || (apply && this.rows() === undefined)) return;
    if (apply && (this.tracking() === "loading" || this.tracking() === "unknown")) {
      this.notice[1]("Write tracking is unavailable. Try again when the zone can be checked."); return;
    }
    if (apply && !window.confirm(`Insert ${this.rows()} row(s) into ${table}? This can activate database triggers.${this.tracking() === "unsupported" ? " This zone cannot track the import if the response is lost." : ""}`)) return;
    if (apply && this.tracking() === "available") {
      const content = this.sql(), rows = this.rows()!;
      this.notice[1]("");
      void this.tracker.submit(bot, { bot, table, rows }, (id) => submitTrackedImport(bot, id, table, content));
      return;
    }
    await this.untracked(bot, table, apply);
  }

  private async untracked(bot: string, table: string, apply: boolean) {
    this.working[1](true); this.notice[1]("");
    const result = await importTable(bot, table, this.sql(), apply);
    this.working[1](false);
    if (this.props.botId !== bot || this.props.table !== table) return;
    if (!result.ok) {
      this.count[1](undefined);
      if (result.status === 401) this.props.onExpired();
      this.notice[1](result.error === "session_moved_retry" ? "Your bot moved to another zone. Try the import again."
        : apply && writeOutcomeUnknown(result.status) ? writeOutcomeWarning : importError(result.status));
      return;
    }
    const conflicts = result.data.existingKeyConflicts;
    this.count[1](conflicts && conflicts > 0 ? undefined : result.data.rows);
    this.notice[1](apply ? `Inserted ${result.data.rows} row(s).` : `Preview: ${result.data.rows} row(s). ${conflicts == null ? "Primary key conflicts cannot be checked." : `${conflicts} row(s) match existing primary keys.`} ${result.data.schemaVerified ? "Column schema matches." : "This older export has no column schema fingerprint; types have not been compared."} Other constraints and duplicate rows within the file are checked during import.`);
    if (apply) { this.content[1](""); this.count[1](undefined); this.props.onApplied(); }
  }
}
