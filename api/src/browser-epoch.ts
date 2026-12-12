/** Select epoch issuance without changing unrelated bots' existing sessions. */
export function useAccessEpoch(mode: string | undefined, roster: string | undefined, botId: string): boolean {
  if (mode === undefined || mode === "0") return false;
  if (mode === "1") return true;
  if (mode !== "selective" || typeof roster !== "string" || roster.length > 65536) {
    throw new Error("Invalid access epoch configuration");
  }
  const parsed: unknown = JSON.parse(roster);
  if (!Array.isArray(parsed) || parsed.length === 0 || parsed.length > 2048
      || parsed.some((value: unknown) => typeof value !== "string" || !/^[1-9][0-9]{0,19}$/.test(value))
      || new Set(parsed).size !== parsed.length) {
    throw new Error("Invalid access epoch roster");
  }
  return parsed.includes(botId);
}
