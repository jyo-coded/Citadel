import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";

const api = process.env.CITADEL_API ?? "http://127.0.0.1:8017";

export default defineConfig({
  plugins: [react()],
  resolve: { alias: { "@": path.resolve(__dirname, "src") } },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: api,
        changeOrigin: false,
        // keep Server-Sent Events streaming through the dev proxy
        configure: (proxy) => {
          proxy.on("proxyRes", (res) => {
            if (res.headers["content-type"]?.includes("text/event-stream")) res.headers["cache-control"] = "no-cache";
          });
        },
      },
    },
  },
  build: { sourcemap: false, chunkSizeWarningLimit: 900 },
});
