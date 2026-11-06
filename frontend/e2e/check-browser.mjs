// Fails loudly (with the install commands) when Playwright or its browser is missing; never skips, never installs.
const HOW = "cd frontend && npm ci && npx playwright install chromium";

try {
  const { chromium } = await import("@playwright/test");
  const browser = await chromium.launch({ timeout: 30000 });
  await browser.close();
} catch (e) {
  console.error("Playwright or its Chromium browser is not installed, or cannot start.");
  console.error(`Install with:  ${HOW}`);
  console.error(String(e instanceof Error ? e.message : e).split("\n")[0]);
  process.exit(1);
}
