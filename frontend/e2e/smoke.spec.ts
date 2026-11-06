import { expect, signIn, test } from "./fixtures";

const KEY = process.env.E2E_ADMIN_TOKEN ?? "";
const BOT = "冒煙測試機器人"; // seeded by e2e/seed.py
const DANGER = "rgb(180, 51, 46)"; // --danger in styles.css, light theme
// Normal text colors in the light theme: --text (#1e1f1c) and --muted (#6b6c66) in styles.css. Hard-coded on purpose:
// reading them from the page would let a restyled card (e.g. color: red) change the baseline too. Update with the palette.
const NORMAL = ["rgb(30, 31, 28)", "rgb(107, 108, 102)"];

test("system key sign-in shows the dashboard", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("button", { name: "登入", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "改用系統管理金鑰登入" }).click();
  await page.getByLabel("系統管理金鑰", { exact: false }).fill(KEY);
  await page.getByRole("button", { name: "登入", exact: true }).click();

  await expect(page.getByRole("navigation", { name: "主選單" }).getByRole("link", { name: "分眾推播" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(BOT);
  await expect(page.getByText("訂閱用戶")).toBeVisible();
});

test("AI settings leave the loading state and show the form", async ({ page }) => {
  await signIn(page);
  await page.goto("/");
  await page.getByRole("link", { name: "AI 客服" }).click();

  await expect(page.getByRole("heading", { name: "回答時機" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Claude 模型與金鑰" })).toBeVisible();
  await expect(page.getByText("載入中…")).toHaveCount(0);
  await expect(page.getByLabel("沒有符合關鍵字時，由 AI 依知識庫回答")).not.toBeChecked();
});

test("campaign name input accepts typing", async ({ page }) => {
  await signIn(page);
  await page.goto("/");
  await page.getByRole("link", { name: "行銷套件" }).click();

  const name = page.getByPlaceholder(/活動名稱/);
  await expect(name).toHaveValue("");
  await name.click();
  await name.pressSequentially("週年慶抽獎");
  await expect(name).toHaveValue("週年慶抽獎");
  // The kind picker changes the button label; typing must survive that re-render.
  await page.getByRole("radio", { name: /問卷表單/ }).click();
  await expect(name).toHaveValue("週年慶抽獎");
});

// name -> [status text, expected time source in the seed: sent_at, scheduled_at, or empty, error text shown in the last column]
const ROWS: [string, string, string | null, string][] = [
  ["B-sent-now", "已送出", "2026-03-04T05:06:07Z", ""],
  ["B-sent-scheduled", "已送出", "2026-03-02T09:10:11Z", ""], // sent_at wins over scheduled_at (2026-03-01T01:02:03Z)
  ["B-failed", "失敗", "2026-03-05T06:07:08Z", "boom"],
  ["B-partial", "部分送達", "2026-03-06T07:08:09Z", "Messenger/Instagram 1 人未送達：outside window"],
  ["B-sent-with-error", "已送出", "2026-03-07T08:09:10Z", "Messenger/Instagram 2 人未送達：old warning"], // old data: sent + error, still visible
  ["B-scheduled", "已排程", "2027-01-02T03:04:05Z", ""],
  ["B-sending", "傳送中", null, ""],
  ["B-cancelled", "已取消", "2026-12-01T00:00:00Z", ""],
  ["B-draft", "草稿", null, ""],
  ["B-unknown", "paused-by-someone", null, ""], // an unknown status is shown as it is, never as "failed"
];
// failed and partial both need attention, so their status text is red (the same --danger). Red is NOT a normal color:
// it is allowed only on these two rows, and the allow-list below still applies to every other row (including the
// error text column, which is --muted on every row).
const RED_ROWS = ["B-failed", "B-partial"];

test("broadcast history shows each status, red only for failed and partial, the error text, and the right time", async ({ page }) => {
  await signIn(page);
  await page.goto("/");
  await page.getByRole("link", { name: "分眾推播" }).click();
  await expect(page.getByRole("row")).toHaveCount(ROWS.length + 1);

  for (const [name, label, iso, error] of ROWS) {
    const row = page.getByRole("row").filter({ has: page.getByRole("cell", { name, exact: true }) });
    const cells = row.getByRole("cell");
    await expect(cells.nth(3), `${name} status text`).toHaveText(label);
    await expect(cells.nth(5), `${name} error text`).toHaveText(error);

    // Computed colors of the whole row (the row, every cell and everything inside) as the browser shows them.
    const rowColors = await row.evaluate((tr) => [tr, ...tr.querySelectorAll("*")].map((e) => getComputedStyle(e).color));
    if (RED_ROWS.includes(name)) {
      const statusColors = await cells.nth(3).evaluate((td) => [td, ...td.querySelectorAll("*")].map((e) => getComputedStyle(e).color));
      // If the CSS red ever changes, DANGER stops matching and this fails: that is the signal to update it.
      expect(statusColors, `${name} status is red`).toContain(DANGER);
    } else {
      // Allow-list: a row that is not failed or partial may only use the two normal text colors, so any other color (red in any
      // notation, white text on a red badge, ...) fails.
      const odd = [...new Set(rowColors.filter((c) => !NORMAL.includes(c)))];
      expect(odd, `${name} uses colors other than the normal text colors ${JSON.stringify(NORMAL)}`).toEqual([]);
    }

    if (iso === null) await expect(cells.nth(4), `${name} time is blank`).toHaveText("");
    else {
      const expected = await page.evaluate((s) => new Date(s).toLocaleString(), iso);
      await expect(cells.nth(4), `${name} time`).toHaveText(expected);
    }
  }
});
