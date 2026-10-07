// Browser end-to-end tests (`make e2e`). Playwright boots its own backend on a
// throwaway encrypted DB (e2e/start-backend.mjs) plus a Vite dev server pointed
// at it, on ports that don't collide with `make dev` (8000 / 5173).
import { defineConfig, devices } from "@playwright/test";

const API_PORT = 8765;
const UI_PORT = 5174;

export default defineConfig({
  testDir: "./e2e",
  // One shared database, so the tests run in order, one at a time.
  fullyParallel: false,
  workers: 1,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  reporter: [["list"]],
  use: {
    baseURL: `http://127.0.0.1:${UI_PORT}`,
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: `node e2e/start-backend.mjs ${API_PORT}`,
      url: `http://127.0.0.1:${API_PORT}/api/auth/status`,
      reuseExistingServer: false,
      timeout: 180_000,
    },
    {
      command: `npx vite --host 127.0.0.1 --port ${UI_PORT} --strictPort`,
      url: `http://127.0.0.1:${UI_PORT}`,
      env: { RECON_API_URL: `http://127.0.0.1:${API_PORT}` },
      reuseExistingServer: false,
      timeout: 180_000,
    },
  ],
});
