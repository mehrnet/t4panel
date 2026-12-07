import { createResource } from "solid-js";
import { trackedWriteCapabilities } from "./tracked-write-api";

export function trackedWriteAvailability(bot: () => string) {
  const [result] = createResource(bot, trackedWriteCapabilities);
  return () => {
    if (result.loading || !result()) return "loading";
    const response = result()!;
    if (response.ok) return response.data.available ? "available" : "unsupported";
    return response.status === 404 || response.status === 405 ? "unsupported" : "unknown";
  };
}
