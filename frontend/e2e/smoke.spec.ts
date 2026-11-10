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

// name -> [status text, expected time source in the seed: sent_at, progress_at (sending/interrupted), scheduled_at, or empty,
// error text shown in the last column, people column text]
const ROWS: [string, string, string | null, string, string][] = [
  ["B-sent-now", "已送出", "2026-03-04T05:06:07Z", "", "1"],
  ["B-sent-scheduled", "已送出", "2026-03-02T09:10:11Z", "", "1"], // sent_at wins over scheduled_at (2026-03-01T01:02:03Z)
  ["B-failed", "失敗", "2026-03-05T06:07:08Z", "boom", "1"],
  ["B-partial", "部分送達", "2026-03-06T07:08:09Z", "Messenger/Instagram 1 人未送達：outside window", "1"],
  ["B-sent-with-error", "已送出", "2026-03-07T08:09:10Z", "Messenger/Instagram 2 人未送達：old warning", "1"], // old data: sent + error, still visible
  ["B-scheduled", "已排程", "2027-01-02T03:04:05Z", "", "1"],
  ["B-sending", "傳送中", "2026-03-08T09:10:11Z", "", "3（傳送中，會增加）"], // shows its last progress time
  ["B-interrupted", "中斷，可能部分送達", "2026-03-09T10:11:12Z", "傳送途中中斷：seed note", "至少 5（實際人數不明）"],
  // progress_at wins over scheduled_at (2026-03-09T00:00:00Z); and 0 is never shown as a bare "0"
  ["B-interrupted-zero", "中斷，可能部分送達", "2026-03-10T11:12:13Z", "傳送途中中斷：seed note", "至少 0（實際人數不明）"],
  // not sent, but red. The time inside the text is shown in local time, like the time column: {local:ISO} is replaced by the
  // browser's own conversion below. "B-missed" is an old row ("2026-03-11 00:00 UTC", no seconds), "B-missed-iso" a new one.
  ["B-missed", "已錯過", "2026-03-11T00:00:00Z", "排程時間 {local:2026-03-11T00:00:00Z} 已過超過 24 小時（上限），沒有送出。", "1"],
  ["B-missed-iso", "已錯過", "2026-03-12T01:02:03Z", "排程時間 {local:2026-03-12T01:02:03Z} 已過超過 24 小時（上限），沒有送出。", "1"],
  ["B-failed-iso", "失敗", "2026-03-13T00:00:00Z", "boom at 2026-03-13T01:02:03+00:00 and 2026-03-13 01:02 UTC", "1"], // not missed: no conversion
  ["B-missed-bad", "已錯過", "2026-03-14T00:00:00Z", "排程時間 2026-13-45T99:99:99+00:00（舊格式 2026-13-45 99:99 UTC）已過超過 24 小時（上限），沒有送出。", "1"], // unreadable times stay as written
  ["B-cancelled", "已取消", "2026-12-01T00:00:00Z", "", "1"],
  ["B-draft", "草稿", null, "", "1"],
  ["B-unknown", "paused-by-someone", null, "", "1"], // an unknown status is shown as it is, never as "failed"
];
// failed, partial, interrupted and missed all need attention, so their status text is red (the same --danger). Red is NOT a
// normal color: it is allowed only on these rows, and the allow-list below still applies to every other row (including the
// error text column, which is --muted on every row). missed was not sent, but nothing will ever send it: a person must act.
const RED_ROWS = ["B-failed", "B-partial", "B-interrupted", "B-interrupted-zero", "B-missed", "B-missed-iso", "B-failed-iso", "B-missed-bad"];

test("broadcast history shows each status, red only for failed, partial, interrupted and missed, the error text, the count and the right time", async ({ page }) => {
  await signIn(page);
  await page.goto("/");
  await page.getByRole("link", { name: "分眾推播" }).click();
  await expect(page.getByRole("row")).toHaveCount(ROWS.length + 1);
  // The missed status is explained on the screen itself, not only in the per-row error text.
  await expect(page.getByText("「已錯過」的推播沒有送出，也不會自動補送、不能取消；需要的話請重新建立。")).toBeVisible();

  const localOf = (s: string) => page.evaluate((v) => new Date(v).toLocaleString(), s);
  for (const [name, label, iso, rawError, count] of ROWS) {
    let error = rawError;
    for (const m of rawError.matchAll(/\{local:([^}]+)\}/g)) error = error.replace(m[0], await localOf(m[1]));
    if (rawError.includes("{local:")) expect(error.includes("UTC") || error.includes("+00:00"), `${name} expected text has no UTC time`).toBe(false);
    const row = page.getByRole("row").filter({ has: page.getByRole("cell", { name, exact: true }) });
    const cells = row.getByRole("cell");
    await expect(cells.nth(3), `${name} status text`).toHaveText(label);
    await expect(cells.nth(5), `${name} error text`).toHaveText(error);
    await expect(cells.nth(2), `${name} people`).toHaveText(count);

    // Computed colors of the whole row (the row, every cell and everything inside) as the browser shows them.
    const rowColors = await row.evaluate((tr) => [tr, ...tr.querySelectorAll("*")].map((e) => getComputedStyle(e).color));
    if (RED_ROWS.includes(name)) {
      const colorsOf = (i: number) => cells.nth(i).evaluate((td) => [td, ...td.querySelectorAll("*")].map((e) => getComputedStyle(e).color));
      const statusColors = await colorsOf(3);
      // If the CSS red ever changes, DANGER stops matching and this fails: that is the signal to update it.
      expect(statusColors, `${name} status is red`).toContain(DANGER);
      // Allow-list for the red rows: the row may use the normal colors plus DANGER, and DANGER only in the status cell,
      // so a red error text, a red name or any third color on a failed/partial/interrupted row fails.
      const odd = [...new Set(rowColors.filter((c) => !NORMAL.includes(c) && c !== DANGER))];
      expect(odd, `${name} uses colors other than the normal ones and ${DANGER}`).toEqual([]);
      for (const i of [0, 1, 2, 4, 5]) {
        const other = [...new Set((await colorsOf(i)).filter((c) => !NORMAL.includes(c)))];
        expect(other, `${name} cell ${i} must not be red`).toEqual([]);
      }
    } else {
      // Allow-list: a row that needs no attention may only use the two normal text colors, so any other color (red in any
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

// The result text after pressing send. The answers are faked at the network level (nothing is really sent), so the
// three statuses can be shown one after the other; the audience count is faked too, so the button is enabled.
test("broadcast send result tells sent, partial and failed apart, warns against resending, and locks the button while sending", async ({ page }) => {
  await signIn(page);
  const answers = [
    { status: "sent", sent_count: 3, error: "" },
    { status: "partial", sent_count: 2, error: "Messenger/Instagram 1 人未送達：outside window" },
    { status: "failed", sent_count: 0, error: "LINE /v2/bot/message/multicast 連線失敗（ReadTimeout），結果不明，可能已送達" },
    { status: "interrupted", sent_count: 0, error: "傳送途中中斷（行程可能被關閉或當機）" },
    // The audience became 0 after the server's check and before the send: nobody received anything.
    { status: "failed", sent_count: 0, error: "傳送前受眾變成 0 人（沒有符合條件的用戶），沒有送出任何訊息。不會自動重送；需要的話請調整條件後重新建立。" },
    // Same words, but 2 people did receive it: that is a normal failure and must keep the "do not resend" warning.
    { status: "failed", sent_count: 2, error: "傳送前受眾變成 0 人（這句話不能讓已有人收到的推播看起來像沒送出）" },
    // The scheduled wording (audience was 0 when the scheduled time came) with nobody reached.
    { status: "failed", sent_count: 0, error: "排程時間到時受眾是 0 人（沒有符合條件的用戶），沒有送出任何訊息。不會自動重送；需要的話請調整條件後重新建立。" },
  ];
  let calls = 0;
  let open: () => void = () => {};
  const gate = new Promise<void>((resolve) => (open = resolve));
  await page.route("**/audience/preview", (route) => route.fulfill({ json: { total: 3, layers: [3], by_channel: { line: 3 } } }));
  await page.route("**/api/admin/bots/*/broadcasts", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    const answer = answers[calls++];
    if (calls === 1) await gate; // the first request stays pending until the test lets it go
    return route.fulfill({
      json: { id: 900 + calls, name: "n", conditions: [], message: { outs: [] }, created_at: "2026-01-01T00:00:00+00:00", sent_at: null, ...answer },
    });
  });
  page.on("dialog", (dialog) => dialog.accept());
  await page.goto("/");
  await page.getByRole("link", { name: "分眾推播" }).click();
  await page.getByLabel("推播名稱（內部用）").fill("結果測試");
  await page.getByLabel("文字").fill("哈囉");
  const send = page.getByRole("button", { name: "立即推播" });
  const colorOf = (text: string | RegExp) => page.getByText(text).first().evaluate((e) => getComputedStyle(e).color);

  await expect(send).toBeEnabled();
  await send.click();
  await expect(page.getByText("推播中…")).toBeVisible();
  await expect(send, "the button is locked while the request runs").toBeDisabled();
  open();
  await expect(page.getByText(/已送出 3 人/)).toBeVisible();
  await expect(send).toBeEnabled();
  expect(NORMAL, "sent result is not red").toContain(await colorOf(/已送出 3 人/));

  await send.click();
  const partial = page.getByText(/部分送達：2 人已收到/);
  await expect(partial).toBeVisible();
  await expect(partial).toContainText("不要直接重送");
  await expect(partial).toContainText("Messenger/Instagram 1 人未送達：outside window");
  expect(await colorOf(/部分送達：2 人已收到/), "partial result is red").toBe(DANGER);

  await send.click();
  const failed = page.getByText(/推播失敗：0 人確定收到/);
  await expect(failed).toBeVisible();
  await expect(failed).toContainText("可能已有人收到");
  await expect(failed).toContainText("不要直接重送");
  await expect(failed).toContainText("結果不明，可能已送達");
  expect(await colorOf(/推播失敗：0 人確定收到/), "failed result is red").toBe(DANGER);
  await expect(page.getByText("LINE 推播失敗")).toHaveCount(0); // Messenger can be the cause too

  // An interrupted send that is still on screen when the answer arrives: 0 must not read as "nobody received it".
  await send.click();
  const interrupted = page.getByText(/傳送中斷：至少 0 人確定收到/);
  await expect(interrupted).toBeVisible();
  await expect(interrupted).toContainText("實際人數不明");
  await expect(interrupted).toContainText("可能已有更多人收到");
  await expect(interrupted).toContainText("不要直接重送");
  expect(await colorOf(/傳送中斷：至少 0 人確定收到/), "interrupted result is red").toBe(DANGER);

  // Failed because the audience emptied just before the send: nothing went out, so no "may have reached someone" warning.
  await send.click();
  const nobody = page.getByText(/沒有推播：傳送前受眾變成 0 人/);
  await expect(nobody).toBeVisible();
  await expect(nobody).toContainText("沒有送出任何訊息");
  await expect(nobody).not.toContainText("可能已有人收到");
  await expect(nobody).not.toContainText("不要直接重送");
  expect(await colorOf(/沒有推播：傳送前受眾變成 0 人/), "nothing-sent result is red").toBe(DANGER);

  // Failed with the same first words but somebody received it: still a normal failure, with the resend warning and no "沒有推播".
  await send.click();
  const someone = page.getByText(/推播失敗：2 人確定收到/);
  await expect(someone).toBeVisible();
  await expect(someone).toContainText("可能已有人收到");
  await expect(someone).toContainText("不要直接重送");
  await expect(someone).not.toContainText("沒有推播：");

  // The scheduled-time wording is recognised as "nothing was sent" too.
  await send.click();
  const scheduledNobody = page.getByText(/沒有推播：排程時間到時受眾是 0 人/);
  await expect(scheduledNobody).toBeVisible();
  await expect(scheduledNobody).not.toContainText("可能已有人收到");
  await expect(scheduledNobody).not.toContainText("不要直接重送");
  expect(await colorOf(/沒有推播：排程時間到時受眾是 0 人/), "scheduled nothing-sent result is red").toBe(DANGER);

  // The request itself fails: the broadcast may or may not have gone out, so the warning must show here as well, and the
  // history is reloaded (the table is not refreshed by the page). "sent-then-abort" really reaches the throwaway backend and
  // creates a broadcast there (the seeded bot has no contacts, so nothing is sent anywhere); the history test above runs first.
  await page.unroute("**/api/admin/bots/*/broadcasts");
  let mode: "500" | "abort" | "sent-then-abort" = "500";
  let listFails = false;
  await page.route("**/api/admin/bots/*/broadcasts", async (route) => {
    if (route.request().method() !== "POST") {
      return listFails ? route.fulfill({ status: 500, contentType: "text/plain", body: "history is down" }) : route.fallback();
    }
    if (mode === "500") return route.fulfill({ status: 500, contentType: "text/plain", body: "Internal Server Error" });
    if (mode === "sent-then-abort") await route.fetch(); // the server did the work, the answer never arrives
    return route.abort();
  });
  const WARNING = [
    "如果不是輸入有誤",
    "可能已經開始傳送、已有人收到",
    "紀錄會在傳送前先寫入",
    "「傳送中」",
    "「中斷，可能部分送達」",
    "兩者都不代表沒送出",
    "查不到紀錄，代表傳送前就失敗，沒有送出",
    "重新整理頁面",
    "這則警告會消失",
    "不要直接重送",
  ];
  const expectWarning = async (text: string | RegExp, why: string) => {
    const message = page.getByText(text).filter({ hasText: WARNING[0] });
    await expect(message, `${why}: message shown`).toBeVisible();
    for (const part of WARNING) await expect(message, `${why}: contains ${part}`).toContainText(part);
    expect(await message.evaluate((e) => getComputedStyle(e).color), `${why}: red`).toBe(DANGER);
  };

  await send.click();
  await expectWarning(/500/, "HTTP 500");
  await expect(send).toBeEnabled(); // not locked after the request ends

  mode = "abort";
  await send.click();
  await expect(page.getByText(/500/)).toHaveCount(0); // the previous message was replaced
  await expectWarning(/Failed to fetch|NetworkError|Load failed/i, "aborted request");

  const created = page.getByRole("cell", { name: "請求中斷測試", exact: true });
  await expect(created).toHaveCount(0);
  mode = "sent-then-abort";
  await page.getByLabel("推播名稱（內部用）").fill("請求中斷測試");
  await send.click();
  await expectWarning(/Failed to fetch|NetworkError|Load failed/i, "answer lost after the server sent");
  await expect(created, "the history was reloaded after the failure (no page refresh)").toBeVisible();

  // The reload itself fails: the error and the warning stay, the old table stays, and the reload error is shown apart.
  listFails = true;
  mode = "500";
  await send.click();
  await expectWarning(/500/, "reload also failing");
  await expect(page.getByText(/推播紀錄讀取失敗/)).toBeVisible();
  await expect(created, "the old table stays").toBeVisible();
});

// An audience of 0: the page says so before sending (the button is locked), and when the preview was stale and the server
// refuses (422, no record), the answer is a clear "nothing was sent" notice: not "sent", and not the generic request-failure
// warning that says the broadcast may have gone out. The refusal comes from the real throwaway backend.
test("broadcast to an audience of 0 shows a clear notice, is neither sent nor a request failure, and leaves no record", async ({ page }) => {
  await signIn(page);
  page.on("dialog", (dialog) => dialog.accept());
  await page.goto("/");
  await page.getByRole("link", { name: "分眾推播" }).click();
  await expect(page.getByRole("cell", { name: "B-sent-now", exact: true })).toBeVisible(); // the history has loaded
  const rowsBefore = await page.getByRole("row").count();
  const send = page.getByRole("button", { name: "立即推播" });
  const addInstagram = async () => {
    await page.locator("main select").nth(0).selectOption("channel");
    await page.locator("main select").nth(1).selectOption("instagram");
    await page.getByRole("button", { name: "＋ 而且" }).click();
  };

  // Real preview: nobody is on Instagram, so the hint shows and the button is locked.
  await addInstagram();
  const hint = page.getByText("目前的篩選結果是 0 人，沒有人可以推播。請調整左邊的條件。");
  await expect(hint).toBeVisible();
  await expect(send).toBeDisabled();
  expect(await hint.evaluate((e) => getComputedStyle(e).color), "the 0 hint is red").toBe(DANGER);

  // A stale preview says 3, the server knows it is 0.
  await page.route("**/audience/preview", (route) => route.fulfill({ json: { total: 3, layers: [3], by_channel: { line: 3 } } }));
  await addInstagram();
  await expect(hint).toHaveCount(0);
  await expect(send).toBeEnabled();
  await page.getByLabel("推播名稱（內部用）").fill("零人測試");
  await page.getByLabel("文字").fill("哈囉");
  await send.click();

  const refused = page.getByText(/沒有推播：受眾是 0 人/);
  await expect(refused).toBeVisible();
  await expect(refused).toContainText("沒有建立任何推播紀錄");
  expect(await refused.evaluate((e) => getComputedStyle(e).color), "the refusal is red").toBe(DANGER);
  await expect(page.locator("form").getByText(/已送出/)).toHaveCount(0); // (the history table has "已送出" rows)
  await expect(page.locator("form").getByText(/推播失敗/)).toHaveCount(0);
  await expect(page.locator("form").getByText("如果不是輸入有誤")).toHaveCount(0); // the "may have gone out" warning is wrong here
  await expect(page.locator("form").getByText("不要直接重送")).toHaveCount(0);
  await expect(send).toBeEnabled(); // not locked after the answer

  await page.reload();
  await page.getByRole("link", { name: "分眾推播" }).click();
  await expect(page.getByRole("row")).toHaveCount(rowsBefore);
  await expect(page.getByRole("cell", { name: "零人測試", exact: true })).toHaveCount(0);
});

// Scheduling and cancelling. These tests add rows to the history (and the server is the real throwaway backend), so they run
// after the history test above, which counts every row. The seeded audience is one WebChat visitor.
// One year from now, to the minute. Worked out here from the clock, with the fixed +08:00 of Asia/Taipei (no daylight saving),
// not by the page's own conversion: SCHEDULE_LOCAL is typed into the datetime-local input, SCHEDULE_ISO is what must reach the server.
const SCHEDULE_MS = Math.floor((Date.now() + 365 * 86400e3) / 60000) * 60000;
const SCHEDULE_LOCAL = new Date(SCHEDULE_MS + 8 * 3600e3).toISOString().slice(0, 16);
const SCHEDULE_ISO = new Date(SCHEDULE_MS).toISOString();

test("scheduled broadcast is created from a local time, listed as scheduled with that time, and can be cancelled after a confirmation", async ({ page }) => {
  await signIn(page);
  const dialogs: string[] = [];
  page.on("dialog", (dialog) => {
    dialogs.push(dialog.message());
    void dialog.accept();
  });
  await page.goto("/");
  await page.getByRole("link", { name: "分眾推播" }).click();
  await expect(page.getByText("符合 1 人")).toBeVisible();
  const local = await page.evaluate((v) => new Date(v).toLocaleString(), SCHEDULE_LOCAL);

  // Immediate sending stays the default: no time input and the old button.
  await expect(page.getByRole("button", { name: "立即推播" })).toBeVisible();
  await expect(page.getByLabel("排程時間（你的本地時間）")).toHaveCount(0);
  await page.getByRole("radio", { name: "排程推播" }).check();
  await expect(page.getByRole("button", { name: "立即推播" })).toHaveCount(0);
  await page.getByLabel("排程時間（你的本地時間）").fill(SCHEDULE_LOCAL);
  await page.getByLabel("推播名稱（內部用）").fill("排程冒煙");
  await page.getByLabel("文字").fill("哈囉");

  const request = page.waitForRequest((r) => r.method() === "POST" && /\/broadcasts$/.test(r.url()));
  await page.getByRole("button", { name: "排程推播" }).click();
  const body = (await request).postDataJSON();
  expect(body.scheduled_at, "sent as an ISO time with a zone, converted from the local time").toBe(SCHEDULE_ISO);

  expect(dialogs[0], "the confirm names the local time").toContain(local);
  expect(dialogs[0], "the confirm names the number of people").toContain("1 人");
  const form = page.locator("form");
  await expect(form.getByText(`已排程：${local} 推播`)).toBeVisible();

  const row = page.getByRole("row").filter({ has: page.getByRole("cell", { name: "排程冒煙", exact: true }) });
  await expect(row.getByRole("cell").nth(3)).toHaveText("已排程");
  await expect(row.getByRole("cell").nth(4), "the scheduled time in local time").toHaveText(local);
  const cancel = row.getByRole("button", { name: "取消排程" });
  await expect(cancel).toBeVisible();
  // Only rows that are still scheduled have the button.
  await expect(page.getByRole("row").filter({ has: page.getByRole("cell", { name: "B-sent-now", exact: true }) }).getByRole("button")).toHaveCount(0);
  await expect(page.getByRole("row").filter({ has: page.getByRole("cell", { name: "B-cancelled", exact: true }) }).getByRole("button")).toHaveCount(0);

  // Declining the confirmation changes nothing.
  let accept = false;
  page.removeAllListeners("dialog");
  page.on("dialog", (dialog) => {
    dialogs.push(dialog.message());
    void (accept ? dialog.accept() : dialog.dismiss());
  });
  const before = dialogs.length;
  await cancel.click();
  expect(dialogs.length).toBe(before + 1);
  expect(dialogs[before], "the cancel confirm names the broadcast").toContain("排程冒煙");
  expect(dialogs[before], "the cancel confirm names the scheduled time").toContain(local);
  await expect(row.getByRole("cell").nth(3)).toHaveText("已排程");

  // While the cancel request runs the button is locked (a second press would meet a 409 for a cancel that worked).
  let release: () => void = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route("**/api/admin/broadcasts/*/cancel", async (route) => {
    await held;
    return route.continue();
  });
  accept = true;
  await cancel.click();
  await expect(cancel, "the cancel button is locked while the request runs").toBeDisabled();
  release();
  await expect(row.getByRole("cell").nth(3)).toHaveText("已取消");
  await page.unroute("**/api/admin/broadcasts/*/cancel");
  // The form no longer says "scheduled" for a row that is cancelled.
  await expect(form.getByText(/已排程：/)).toHaveCount(0);
  await expect(row.getByRole("button")).toHaveCount(0);
  await expect(row.getByRole("cell").nth(4), "the time stays visible after cancelling").toHaveText(local);
  await expect(page.getByText(/取消排程失敗/)).toHaveCount(0);
});

test("scheduling blocks a past time in the browser, shows the server's refusal as written, and shows a failed cancel as written", async ({ page }) => {
  await signIn(page);
  const dialogs: string[] = [];
  page.on("dialog", (dialog) => {
    dialogs.push(dialog.message());
    void dialog.accept();
  });
  const posts: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && /\/broadcasts$/.test(r.url())) posts.push(r.url());
  });
  await page.goto("/");
  await page.getByRole("link", { name: "分眾推播" }).click();
  await expect(page.getByText("符合 1 人")).toBeVisible();
  await page.getByRole("radio", { name: "排程推播" }).check();
  await page.getByLabel("推播名稱（內部用）").fill("過去時間測試");
  await page.getByLabel("文字").fill("哈囉");
  const when = page.getByLabel("排程時間（你的本地時間）");
  const submit = page.getByRole("button", { name: "排程推播" });
  const form = page.locator("form");

  // A past time never reaches the confirm dialog or the server.
  await when.fill("2020-01-01T00:00");
  await submit.click();
  const past = form.getByText("排程時間已過，請選擇未來的時間。");
  await expect(past).toBeVisible();
  expect(await past.evaluate((e) => getComputedStyle(e).color), "the past-time notice is red").toBe(DANGER);
  expect(dialogs, "no confirm for a past time").toEqual([]);
  expect(posts, "no request for a past time").toEqual([]);
  await expect(submit).toBeEnabled();

  // The server refuses a past time too (here the browser check is bypassed by rewriting the request): its message is shown
  // as written; the validation error comes as an array, which must become text, not "[object Object]" or JSON.
  await when.fill(SCHEDULE_LOCAL);
  await page.route("**/api/admin/bots/*/broadcasts", (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    return route.continue({ postData: JSON.stringify({ ...route.request().postDataJSON(), scheduled_at: "2020-01-01T00:00:00.000Z" }) });
  });
  await submit.click();
  const refused = form.getByText(/scheduled_at must be in the future/);
  await expect(refused).toBeVisible();
  await expect(refused).toContainText("Value error, scheduled_at must be in the future");
  await expect(refused).toContainText("scheduled_at：Value error, scheduled_at must be in the future"); // "field：message", not JSON, not "422 ..."
  await expect(refused).not.toContainText("422");
  await expect(refused).not.toContainText("Unprocessable");
  // A refused schedule creates nothing and sends nothing, so the immediate-send warning must not appear.
  await expect(refused).toContainText("沒有建立排程");
  await expect(refused, "a refusal (4xx) is not an unknown outcome").not.toContainText("不確定");
  await expect(refused).not.toContainText("可能已經開始傳送");
  await expect(refused).not.toContainText("不要直接重送");
  await expect(refused).not.toContainText("[object Object]");
  await expect(refused).not.toContainText('"msg"');
  expect(await refused.evaluate((e) => getComputedStyle(e).color), "the server refusal is red").toBe(DANGER);
  expect(dialogs.length, "the confirm was shown once for the refused request").toBe(1);
  await page.unroute("**/api/admin/bots/*/broadcasts");

  // A cancel that the server refuses (409): its message is shown as written and the table is reloaded. The broadcast is
  // really created, then cancelled behind the page's back, so the page still believes it is scheduled.
  await page.getByLabel("推播名稱（內部用）").fill("排程衝突測試");
  await submit.click();
  const row = page.getByRole("row").filter({ has: page.getByRole("cell", { name: "排程衝突測試", exact: true }) });
  await expect(row.getByRole("cell").nth(3)).toHaveText("已排程");
  const headers = { "X-Admin-Token": KEY };
  const list = await (await page.request.get("/api/admin/bots/1/broadcasts", { headers })).json();
  const id = list.find((b: { name: string }) => b.name === "排程衝突測試").id;
  const first = await page.request.post(`/api/admin/broadcasts/${id}/cancel`, { headers });
  expect(first.status()).toBe(200);

  await row.getByRole("button", { name: "取消排程" }).click();
  const failed = page.getByText(/取消排程失敗/);
  await expect(failed).toBeVisible();
  await expect(failed).toContainText("只有排程中的推播可以取消");
  expect(await failed.evaluate((e) => getComputedStyle(e).color), "the failed cancel is red").toBe(DANGER);
  await expect(row.getByRole("cell").nth(3), "the table was reloaded").toHaveText("已取消");
  await expect(row.getByRole("button")).toHaveCount(0);

  // A later cancel that works clears the old red message.
  await page.getByLabel("推播名稱（內部用）").fill("排程清除舊錯誤");
  await submit.click();
  const row2 = page.getByRole("row").filter({ has: page.getByRole("cell", { name: "排程清除舊錯誤", exact: true }) });
  await expect(row2.getByRole("cell").nth(3)).toHaveText("已排程");
  await expect(failed, "the old failure is still shown before the next cancel").toBeVisible();
  await row2.getByRole("button", { name: "取消排程" }).click();
  await expect(row2.getByRole("cell").nth(3)).toHaveText("已取消");
  await expect(page.getByText(/取消排程失敗/), "the old failure is gone after a cancel that worked").toHaveCount(0);
});

test("scheduling with no time shows a notice, and switching back to immediate sends an immediate broadcast", async ({ page }) => {
  await signIn(page);
  const dialogs: string[] = [];
  page.on("dialog", (dialog) => {
    dialogs.push(dialog.message());
    void dialog.accept();
  });
  const posts: { scheduled_at?: string }[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && /\/broadcasts$/.test(r.url())) posts.push(r.postDataJSON());
  });
  await page.goto("/");
  await page.getByRole("link", { name: "分眾推播" }).click();
  await expect(page.getByText("符合 1 人")).toBeVisible();
  await page.getByLabel("推播名稱（內部用）").fill("切回立即");
  await page.getByLabel("文字").fill("哈囉");
  const form = page.locator("form");

  // No time chosen: a red notice, no confirm, no request.
  await page.getByRole("radio", { name: "排程推播" }).check();
  await page.getByRole("button", { name: "排程推播" }).click();
  const empty = form.getByText("請選擇排程時間。");
  await expect(empty).toBeVisible();
  expect(await empty.evaluate((e) => getComputedStyle(e).color), "the empty-time notice is red").toBe(DANGER);
  expect(dialogs).toEqual([]);
  expect(posts).toEqual([]);

  // A time is filled in, then the choice goes back to immediate: what is sent is an immediate broadcast.
  await page.getByLabel("排程時間（你的本地時間）").fill(SCHEDULE_LOCAL);
  await page.getByRole("radio", { name: "立即推播" }).check();
  await expect(page.getByLabel("排程時間（你的本地時間）")).toHaveCount(0);
  await page.getByRole("button", { name: "立即推播" }).click();
  await expect(form.getByText(/已送出 1 人/)).toBeVisible();
  expect(posts.length).toBe(1);
  expect(posts[0].scheduled_at, "no scheduled_at in an immediate request").toBeUndefined();
  expect(dialogs[0]).toContain("確定推播給 1 人");
  expect(dialogs[0], "the confirm does not talk about a schedule").not.toContain("排程");
});

// A schedule request that fails with a 5xx or without any answer: the server may have written the row first (it commits before it
// answers), so the page must not say "nothing was created", must send people to the history, and must reload it. Here the real
// server does create the row and only the answer is replaced, so the reload is visible as the new row.
test("a schedule request that fails with a 5xx or a lost connection says it is not known whether it was created, and reloads the history", async ({ page }) => {
  await signIn(page);
  page.on("dialog", (dialog) => void dialog.accept());
  await page.goto("/");
  await page.getByRole("link", { name: "分眾推播" }).click();
  await expect(page.getByText("符合 1 人")).toBeVisible();
  await page.getByRole("radio", { name: "排程推播" }).check();
  await page.getByLabel("排程時間（你的本地時間）").fill(SCHEDULE_LOCAL);
  await page.getByLabel("文字").fill("哈囉");
  const form = page.locator("form");
  let mode: "504" | "abort" = "504";
  await page.route("**/api/admin/bots/*/broadcasts", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    await route.fetch(); // the server did the work, the answer is lost or replaced
    if (mode === "abort") return route.abort();
    return route.fulfill({ status: 504, contentType: "text/plain", body: "Gateway Timeout" });
  });

  for (const [m, name, shows] of [["504", "不確定五零四", /504/], ["abort", "不確定連線中斷", /Failed to fetch|NetworkError|Load failed/i]] as const) {
    mode = m;
    await page.getByLabel("推播名稱（內部用）").fill(name);
    await page.getByRole("button", { name: "排程推播" }).click();
    const message = form.getByText(/不確定是否已建立排程/);
    await expect(message, `${m}: unknown outcome`).toBeVisible();
    await expect(message).toContainText("先看下方推播紀錄");
    await expect(message).toContainText(shows);
    await expect(message, `${m}: must not claim nothing was created`).not.toContainText("沒有建立排程");
    await expect(message, `${m}: no immediate-send warning`).not.toContainText("可能已經開始傳送");
    expect(await message.evaluate((e) => getComputedStyle(e).color), `${m}: red`).toBe(DANGER);
    const row = page.getByRole("row").filter({ has: page.getByRole("cell", { name, exact: true }) });
    await expect(row.getByRole("cell").nth(3), `${m}: the history was reloaded and shows the row`).toHaveText("已排程");
    await row.getByRole("button", { name: "取消排程" }).click(); // leave nothing scheduled behind
    await expect(row.getByRole("cell").nth(3)).toHaveText("已取消");
  }
});

// The validation error of FastAPI is an array. Every entry is shown, one per line, as "field：message" without the "body" part
// of its location.
test("a 422 with several validation errors shows each on its own line without the body prefix", async ({ page }) => {
  await signIn(page);
  page.on("dialog", (dialog) => void dialog.accept());
  await page.goto("/");
  await page.getByRole("link", { name: "分眾推播" }).click();
  await expect(page.getByText("符合 1 人")).toBeVisible();
  await page.route("**/api/admin/bots/*/broadcasts", (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    return route.fulfill({
      status: 422,
      json: {
        detail: [
          { type: "value_error", loc: ["body", "name"], msg: "first problem", input: "x" },
          { type: "value_error", loc: ["body", "scheduled_at"], msg: "second problem", input: "y" },
        ],
      },
    });
  });
  await page.getByRole("radio", { name: "排程推播" }).check();
  await page.getByLabel("排程時間（你的本地時間）").fill(SCHEDULE_LOCAL);
  await page.getByLabel("推播名稱（內部用）").fill("多個錯誤");
  await page.getByLabel("文字").fill("哈囉");
  await page.getByRole("button", { name: "排程推播" }).click();
  const message = page.locator("form").getByText(/沒有建立排程/);
  await expect(message).toBeVisible();
  const text = await message.innerText();
  expect(text, "both errors, one per line, in order").toContain("name：first problem\nscheduled_at：second problem");
  expect(text).not.toContain("body");
  expect(text).not.toContain("{");
});

// 核銷 is one way. The button locks while the request runs, so a double click redeems once, and 撤銷核銷 asks first.
// Uses the seeded redeem campaign (one unredeemed prize); it leaves the prize unredeemed again.
test("redeeming a prize locks the button, a double click does not undo it, and undoing asks first", async ({ page }) => {
  await signIn(page);
  await page.goto("/");
  await page.getByRole("link", { name: "行銷套件" }).click();
  await page.getByRole("link", { name: "冒煙兌換活動" }).click();
  await page.getByRole("tab", { name: "得獎名單" }).click();
  const row = page.getByRole("row").filter({ has: page.getByRole("cell", { name: "冒煙獎品", exact: true }) });
  const calls: string[] = [];
  await page.route("**/api/admin/rewards/*/*", async (route) => {
    calls.push(route.request().url().split("/").pop() ?? "");
    await new Promise((r) => setTimeout(r, 600));
    return route.fallback();
  });

  const redeem = row.getByRole("button", { name: "核銷", exact: true });
  await redeem.evaluate((el: HTMLElement) => { el.click(); el.click(); }); // two clicks before the page can re-render
  await expect(redeem, "locked while the request runs").toBeDisabled();
  await expect(row.getByText(/^已核銷/)).toBeVisible();
  await page.waitForTimeout(800);
  expect(calls, "one redeem request, no second one that would toggle it back").toEqual(["redeem"]);
  await expect(row.getByText(/^已核銷/)).toBeVisible();

  const dialogs: string[] = [];
  let answer = false;
  page.on("dialog", (d) => { dialogs.push(d.message()); return answer ? d.accept() : d.dismiss(); });
  await row.getByRole("button", { name: "撤銷核銷" }).click();
  await expect.poll(() => dialogs.length).toBe(1);
  expect(dialogs[0]).toContain("撤銷");
  expect(dialogs[0]).toContain("冒煙獎品");
  await page.waitForTimeout(800);
  expect(calls, "declining the confirmation sends nothing").toEqual(["redeem"]);
  await expect(row.getByText(/^已核銷/)).toBeVisible();

  answer = true;
  await row.getByRole("button", { name: "撤銷核銷" }).click();
  await expect(row.getByRole("button", { name: "核銷", exact: true })).toBeVisible();
  await expect(row.getByText(/^已核銷/)).toHaveCount(0);
  expect(calls).toEqual(["redeem", "unredeem"]);
});

// The agent reply form locks while sending: clicking and pressing Enter several times sends once.
test("inbox reply locks the form while sending and sends once", async ({ page }) => {
  await signIn(page);
  await page.goto("/");
  await page.getByRole("link", { name: "即時客服" }).click();
  await page.getByRole("tab", { name: "全部" }).click();
  await page.locator(".conv").first().click();
  const input = page.getByPlaceholder(/以真人客服身分回覆/);
  const send = page.getByRole("button", { name: /^送出/ });
  let posts = 0;
  await page.route("**/api/admin/contacts/*/reply", async (route) => {
    posts += 1;
    await new Promise((r) => setTimeout(r, 700));
    return route.fallback();
  });
  await input.fill("只送一次");
  await page.locator("form.chat-form").evaluate((f: HTMLFormElement) => { f.requestSubmit(); f.requestSubmit(); }); // two submits before the page can re-render
  await expect(send).toBeDisabled();
  await expect(input).toBeDisabled();
  await expect(input).toBeEnabled();
  await expect(input).toHaveValue("");
  await expect(page.getByRole("log").getByText("只送一次")).toHaveCount(1);
  expect(posts).toBe(1);
});

// A 502 from reply means the channel did not answer: the message may have arrived. Red warning, the text stays in the box,
// the message list is reloaded. Any other error is shown as the server wrote it.
test("inbox reply that fails with 502 warns it may have been delivered, other errors are shown as written", async ({ page }) => {
  await page.clock.install(); // lets us stop the 3-second polling below, so only an explicit reload can fetch the message list
  await signIn(page);
  await page.goto("/");
  await page.getByRole("link", { name: "即時客服" }).click();
  await page.getByRole("tab", { name: "全部" }).click();
  await page.locator(".conv").first().click();
  const input = page.getByPlaceholder(/以真人客服身分回覆/);
  await expect(input).toBeVisible();
  await page.clock.pauseAt(new Date(Date.now() + 3600e3)); // polling is off from here on
  await page.waitForTimeout(500);
  let status = 502;
  await page.route("**/api/admin/contacts/*/reply", (route) =>
    route.fulfill({ status, json: { detail: status === 502 ? "LineError: timeout" : "客服不可用" } }),
  );
  let loads = 0;
  page.on("request", (r) => { if (/\/contacts\/\d+\/messages$/.test(r.url())) loads += 1; });

  await input.fill("可能送出了");
  const before = loads;
  await input.press("Enter");
  const warning = page.getByRole("alert").filter({ hasText: "可能已送達" });
  await expect(warning).toBeVisible();
  await expect(warning).toContainText("請先確認");
  await expect(warning).toContainText("再決定是否重送");
  expect(await warning.evaluate((e) => getComputedStyle(e).color)).toBe(DANGER);
  await expect(input).toHaveValue("可能送出了");
  await expect(input).toBeEnabled();
  await expect.poll(() => loads, "message list reloaded").toBeGreaterThan(before);

  status = 400;
  await input.press("Enter");
  await expect(page.getByText("客服不可用")).toBeVisible();
  await expect(page.getByText("可能已送達")).toHaveCount(0);
});
