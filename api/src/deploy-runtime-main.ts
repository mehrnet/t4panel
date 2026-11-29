import { nativeRuntimeOwner } from "./native-runtime-owner.js";
import { readFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { combinedRuntimeOwner } from "./combined-runtime-owner.js";
import { deployRuntime } from "./deploy-runtime.js";
import { nginxRuntimeOwner } from "./nginx-runtime-owner.js";
import { pilotBotIds } from "./pilot-bots.js";
import { recoverRuntimeSwitch } from "./runtime-switch.js";
import { schedulerReadiness } from "./scheduler-readiness.js";

const [action, file] = process.argv.slice(2);
if (!file || (action !== "switch" && action !== "recover")) throw new Error("Expected switch or recover and a config file");
const settings = JSON.parse(await readFile(file, "utf8"));
const { bot, uid, gid, output, nginx, probeJob } = settings;
if (!pilotBotIds.has(bot)) throw new Error("Bot outside pilot");
const tenant = resolve(output, bot);
const owner = settings.native ? nativeRuntimeOwner({ ...settings, tenant }) : combinedRuntimeOwner(nginxRuntimeOwner({ ...nginx, tenant }), { tenant, uid, gid },
  schedulerReadiness({ logRoot: join(tenant, "scheduler", "logs"), botId: bot, jobId: probeJob }));
if (action === "recover") await recoverRuntimeSwitch(tenant, owner);
else await deployRuntime(settings, owner);
