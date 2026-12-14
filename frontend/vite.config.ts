import { existsSync } from "node:fs";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    allowedHosts: [".ts.net"],
    proxy: {
      "/api": {
        target:
          process.env.API_PROXY ||
          (existsSync("/.dockerenv")
            ? "http://api:8000"
            : "http://127.0.0.1:8000"),
        changeOrigin: false,
        timeout: 600_000,
        proxyTimeout: 600_000,
      },
      "/_blobs": {
        target:
          process.env.API_PROXY ||
          (existsSync("/.dockerenv")
            ? "http://api:8000"
            : "http://127.0.0.1:8000"),
        changeOrigin: false,
      },
    },
  },
});
