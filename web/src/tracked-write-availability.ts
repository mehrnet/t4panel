import { createResource } from "solid-js";
import { trackedWriteCapabilities } from "./tracked-write-api";

type Feature = "query" | "cell" | "batch" | "import";

export function trackedWriteFeatures(bot: () => string) {
  const [result] = createResource(bot, trackedWriteCapabilities);
  return (feature: Feature) => {
    if (result.loading || !result()) return "loading";
    const response = result()!;
    if (response.ok) return response.data.available && (feature === "query"
      || (feature === "cell" && response.data.cellAvailable === true)
      || (feature === "batch" && response.data.batchAvailable === true)
      || (feature === "import" && response.data.importAvailable === true))
      ? "available" : "unsupported";
    return response.status === 404 || response.status === 405 ? "unsupported" : "unknown";
  };
}

export function trackedWriteAvailability(bot: () => string, feature: Feature = "query") {
  const features = trackedWriteFeatures(bot);
  return () => features(feature);
}
