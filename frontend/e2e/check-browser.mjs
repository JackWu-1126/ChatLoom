// Fails loudly (with the install command) when the Playwright browser is missing; never skips.
import { chromium } from "@playwright/test";

try {
  const browser = await chromium.launch({ timeout: 30000 });
  await browser.close();
} catch (e) {
  console.error("Playwright's Chromium browser is not installed or cannot start.");
  console.error("Install it once with:  cd frontend && npx playwright install chromium");
  console.error(String(e instanceof Error ? e.message : e).split("\n")[0]);
  process.exit(1);
}
