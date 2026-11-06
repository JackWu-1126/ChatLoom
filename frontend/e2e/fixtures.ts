import { expect, test as base, type Page } from "@playwright/test";

const KEY = process.env.E2E_ADMIN_TOKEN ?? "";

/** Every test fails if the browser tries to reach a host other than the local backend. */
export const test = base.extend<{ outside: string[] }>({
  outside: [
    async ({ context }, use) => {
      const seen: string[] = [];
      await context.route("**/*", (route) => {
        const u = new URL(route.request().url());
        if (u.hostname === "127.0.0.1" || u.protocol === "data:" || u.protocol === "blob:") return route.continue();
        seen.push(route.request().url());
        return route.abort();
      });
      await use(seen);
      expect(seen, "requests to non-local hosts").toEqual([]);
    },
    { auto: true },
  ],
});

/** Opens the dashboard already signed in with the system key. */
export async function signIn(page: Page) {
  await page.addInitScript((token) => localStorage.setItem("chatloom-auth", JSON.stringify({ kind: "system", token })), KEY);
}

export { expect };
