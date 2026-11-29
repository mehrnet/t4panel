import { readFile } from "node:fs/promises";
import { checkNativeWorkerLayout } from "./native-worker-layout.js";

const [file, ...extra] = process.argv.slice(2);
if (!file || extra.length) throw new Error("Expected one operator-owned worker layout JSON file");

const { root, profiles } = JSON.parse(await readFile(file, "utf8"));
await checkNativeWorkerLayout(root, profiles);
console.log("Native worker filesystem layout validated");
