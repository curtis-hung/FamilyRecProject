import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": {
        // RECON_API_URL lets the browser tests (`make e2e`) point the UI at their
        // own backend on a throwaway DB, leaving a running `make dev` alone.
        target: process.env.RECON_API_URL ?? "http://127.0.0.1:8000",
        changeOrigin: false,
      },
    },
  },
});
