import { defineConfig } from "@playwright/test";

// e2e/run.sh starts a throwaway backend and sets these. Reports and screenshots go outside the repo (E2E_OUT).
const out = process.env.E2E_OUT;
const baseURL = process.env.E2E_BASE_URL;
if (!out || !baseURL) throw new Error("Run the smoke tests through e2e/run.sh (it sets E2E_OUT and E2E_BASE_URL).");

export default defineConfig({
  testDir: "./e2e",
  outputDir: `${out}/results`,
  forbidOnly: true, // a leftover test.only fails the run, locally too (not only in CI)
  workers: 1,
  retries: 0,
  timeout: 30000,
  expect: { timeout: 8000 },
  reporter: [["list"]],
  use: {
    baseURL,
    locale: "zh-TW",
    timezoneId: "Asia/Taipei",
    colorScheme: "light",
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
    launchOptions: { args: ["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"] },
  },
});
