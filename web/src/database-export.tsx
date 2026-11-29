import { createSignal } from "solid-js";
import { downloadTable } from "./api";

export function DatabaseExport(props: { botId: string; table: string; onExpired: () => void }) {
  const [exporting, setExporting] = createSignal(false);
  async function run() {
    if (!props.table || exporting()) return;
    setExporting(true);
    const result = await downloadTable(props.botId, props.table);
    setExporting(false);
    if (!result.ok) {
      if (result.status === 401) props.onExpired();
      else window.alert(result.status === 413 ? "Table export exceeds 16 MiB." : "Export failed. Only supported InnoDB tables without generated columns can be exported.");
      return;
    }
    const url = URL.createObjectURL(result.data); const link = document.createElement("a");
    link.href = url; link.download = "table-export.sql"; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return <button type="button" disabled={exporting()} title="Export this table; triggers and other tables are not included" onClick={() => void run()}>{exporting() ? "Exporting…" : "Export SQL"}</button>;
}
