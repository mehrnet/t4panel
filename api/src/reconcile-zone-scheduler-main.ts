import { reconcileZoneScheduler } from "./reconcile-zone-scheduler.js";

const [bot, deployment, tenant, generated, published, runtime] = process.argv.slice(2);
if (!bot || !deployment || !tenant || !generated || !published || !runtime) {
  throw new Error("Expected bot ID, deployment ID, tenant path, generated path, output path, and runtime path or legacy");
}
await reconcileZoneScheduler({ generated, published, runtime: runtime === "legacy" ? null : runtime,
  scope: { bot, deployment, tenant } });
