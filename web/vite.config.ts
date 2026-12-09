import { defineConfig } from "vite";
import solid from "vite-plugin-solid";

export default defineConfig({
  plugins: [solid()],
  define: { __T4PANEL_API_ORIGIN__: JSON.stringify(process.env.VITE_T4PANEL_API_ORIGIN || "https://t4panel-api.mehrnet.com") },
});
