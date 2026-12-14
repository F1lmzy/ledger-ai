import { defineConfig } from "@playwright/test";
const baseURL = process.env.WORKBENCH_URL || "http://127.0.0.1:5176";
export default defineConfig({
  use: { baseURL },
  webServer: process.env.WORKBENCH_URL
    ? undefined
    : {
        command: "npm run dev -- --port 5176 --strictPort",
        url: baseURL,
      },
});
