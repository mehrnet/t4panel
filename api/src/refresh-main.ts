import { refreshPlacement } from "./refresh-placement.js";

const count = await refreshPlacement({
  account: process.env.T4PANEL_D1_ACCOUNT ?? "",
  database: process.env.T4PANEL_D1_DATABASE ?? "",
  token: process.env.T4PANEL_D1_READ_TOKEN ?? "",
  output: process.env.T4PANEL_PLACEMENT_SNAPSHOT ?? "",
  groupReadable: process.env.T4PANEL_PLACEMENT_GROUP_READ === "1",
}).catch(() => {
  console.error("Placement refresh failed");
  process.exitCode = 1;
});
if (count !== undefined) console.log("Published fresh pilot placements:", count);
