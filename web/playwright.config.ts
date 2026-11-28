import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  timeout: 30_000,
  use: {
    baseURL: "http://127.0.0.1:7421",
    channel: "chrome",
    headless: true,
  },
  webServer: {
    command: "node ./e2e/start-e2e-server.mjs",
    url: "http://127.0.0.1:7421/api/health",
    reuseExistingServer: false,
    timeout: 30_000,
  },
});
