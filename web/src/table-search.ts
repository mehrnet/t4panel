import { zoneRead, type Result } from "./api";

export type TablePage = {
  tables: string[];
  rowCounts?: Record<string, number>;
  nextOffset: number | null;
  total?: number;
  searchScope?: "database" | "page";
};

export async function readTablePage(key: string, signal: AbortSignal): Promise<Result<TablePage>> {
  const params = new URLSearchParams(key);
  const searching = params.has("q");
  let result = await zoneRead<TablePage>("database", null, "?" + params, signal);
  let searchScope: "database" | "page" = "database";
  if (searching && !result.ok && result.status === 400 && !signal.aborted) {
    params.delete("q");
    result = await zoneRead<TablePage>("database", null, "?" + params, signal);
    searchScope = "page";
  }
  return result.ok ? { ok: true, data: { ...result.data, searchScope } } : result;
}
