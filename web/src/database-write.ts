/** A missing or failed response does not prove that a database write rolled back. */
export function writeOutcomeUnknown(status: number): boolean {
  return status === 0 || status === 408 || status >= 500;
}

export const writeOutcomeWarning = "The write may have completed. Inspect the data before retrying.";
