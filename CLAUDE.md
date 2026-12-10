# ChatLoom — 給接手的 Claude

原創的對話式行銷／客服平台，功能參考 BotBonnie（台灣 LINE/Messenger 聊天機器人平台）。
**只參考功能與流程，不可使用 BotBonnie / Appier 的名稱、商標、文案、圖像。** ChatLoom 是暫名，集中在 `backend/app/config.py` 的 `PRODUCT_NAME` 與 `frontend/src/brand.ts`。

## 必讀
- `docs/REFERENCE_INVENTORY.md`：參考產品的功能盤點（REA 擷取公開網站，後台未觀察）。
- `docs/ROADMAP.md`：各階段範圍與進度。
- `README.md`：架構、啟動、LINE 串接步驟。

## 使用者決定（2026-11-02）
- 四個模組都要：腳本＋WebChat、標籤／推播／即時客服、AI 客服 Agent、行銷套件＋用戶旅程。
- Phase 2 範圍（2026-11-02 確認）：全部四項（核心問答、測試面板、AI 貼標、AI 分析）；檢索用本機 BM25（不接 embedding）；AI 掛在「未命中關鍵字」＋腳本節點；API key 用環境變數，可每個機器人覆寫。
- AI 預設模型改為 `claude-sonnet-5-5`（2026-11-02）。
- Phase 3 範圍（2026-11-02 確認）：問卷表單、輪盤＋刮刮樂、集點卡＋每日簽到、序號（發放＋驗證）＋好友邀請；遊戲／集點等用「網頁小活動頁」（帶簽章連結辨識用戶，不用 LIFF）；發票登錄這輪不做。
- Phase 4 範圍（2026-11-02 確認）：用戶旅程核心（觸發／條件／等待／推送＋排程器＋節點成效）、A/B 實驗＋旅程模板、導流工具（帶參數 QR／短網址）、數據報表（用戶指標、互動熱點、客服報表）；旅程觸發只用平台內事件，不做網站追蹤碼。
- 之後項目的順序（2026-11-02）：先做「多使用者與權限」。角色＝管理員／行銷／客服；Email＋密碼登入；第一位管理員要用 CHATLOOM_ADMIN_TOKEN 建立；管理金鑰保留為系統金鑰。
- 2026-11-02 使用者要求把剩下三項都做：客服指派與績效 → Messenger／IG → Postgres 與部署（依此順序）。
- 第一個真實渠道：LINE 官方帳號。
- 技術：Python 後端（FastAPI + SQLAlchemy 2 + SQLite），React + Vite + TS + @xyflow/react 後台。
- 介面語言：繁體中文。

## 現況
- ROADMAP 全部完成（Phase 1–4、多使用者權限、客服指派、Messenger／IG、Postgres 部署）。`backend` 44 個 pytest 在 SQLite 與 PostgreSQL 16 都通過；前端 `tsc`、build 通過；docker compose 整套已實際啟動驗證（兩個 worker 旅程不重複推送）。
- LINE、Meta 都只用 mock 測過；Claude API 只用假替身測過（本機沒有 key），真實回答品質尚未驗證。
- ROADMAP「之後（尚未排定）」的項目開始前先跟使用者確認。
- 使用者曾用系統 Python 跑舊版後端導致新 API 不存在；啟動一律用 `backend\.venv\Scripts\python -m uvicorn app.main:app --reload`。

## 慣例
- 腳本圖格式 = React Flow 的 nodes/edges；出口 handle id 必須與 `backend/app/engine.py` 的 `_next()` 一致（`next`、`btn-i`、`rule-i`、`else`、`branch-i`），前端定義在 `frontend/src/flow/nodeTypes.ts`。
- 訊息格式為渠道中立的 dict（見 engine.py 檔頭），各渠道在 `app/channels/` 轉換。
- `ai` 節點出口 handle id 是 `handoff`；contact.state `{"await": "ai"}` 表示停在 AI 節點。
- `campaign` 節點出口是 `next`；問卷進行中 contact.state 為 `{"await": "survey", campaign_id, q, answers, ...}`，選項按鈕 payload 為 `svy:{campaign}:{q}:{option}`。
- 活動各類型的 `settings` 欄位說明在 `app/campaigns.py` 檔頭；顧客頁是原生 JS（`app/static/campaign.js`），不經 Vite。settings 裡引用其他資源的 id（例如 `code_pool_id`），儲存時要確認屬於同一個機器人，使用時也要再擋一次。
- 核銷是單向的（`/rewards/{id}/redeem`），撤銷用 `/rewards/{id}/unredeem`；兩者權限相同，客服只能用在自己負責的機器人（2026-11-10 使用者確認）。
- 收件匣真人回覆收到 502 時，保留文字並提示「可能已送達」，避免重送。
- 時間欄位一律用 `models.UTCDateTime`（存無時區 UTC、讀回帶 UTC），API 輸出的 isoformat 才會有 `+00:00`。
- 旅程節點格式寫在 `app/journeys.py` 檔頭；出口 handle：condition 是 `yes`/`no`，split 是 `branch-i`，其餘 `next`。前端定義在 `frontend/src/journey/journeyTypes.ts`。
- 事件只建立 JourneyRun（wake_at=now），實際推送都由 `journeys.run_due()` 執行；測試裡 `CHATLOOM_SCHEDULER_INTERVAL=0` 關掉背景執行緒，用 `run_due(db, now=...)` 推進時間。
- 處理中的 JourneyRun 用 `wake_at` 當租約（期限 5 分鐘）：認領、每則送出前、收尾都用條件式 UPDATE 確認自己仍持有，被接手就停下不寫。新增會寫 JourneyRun 的地方也要帶這個條件。SQLite 上第二則起傳送期間會佔寫入鎖（只影響本機開發；正式環境是 PostgreSQL）。
- 傳訊一律透過 `conversation.push()`／`deliver()`，渠道錯誤統一是 `channels.base.ChannelError`（LineError、MetaError 都繼承它）。
- 轉真人一律呼叫 `engine.open_handoff()`，它會建立 Handoff 紀錄並觸發自動指派（`assignment.auto_assign`）。
- 旅程事件掛點：`tags.add_tags`（貼標、轉換）、`conversation.receive`（follow）、`campaigns._log`（參加活動）、`links.attribute`（導流加入）。
- 呼叫 Claude 一律經過 `app/ai.py` 的 `call_claude()`，測試用 monkeypatch 替換（見 `tests/test_ai.py` 的 FakeClaude），不要在測試打真 API。
- **資料庫結構變更一律寫 Alembic 遷移**：改 models 後在 backend 跑 `alembic revision --autogenerate -m "..."`，檢查產生的檔案，再 `alembic check`。啟動時 `db.prepare_database()` 會自動升級；`add_missing_columns()` 只用於接軌「遷移出現前」的舊開發資料庫，不要再依賴它加新欄位。
- 程式要同時相容 SQLite 與 PostgreSQL：不要對 Boolean 做 sum（用 `case`）、字串欄位注意長度（PG 會檢查）、新的 Contact/Tag 名稱等外部輸入要截斷。
- 後台 API 都在 `/api/admin`，用 `Authorization: Bearer <session>` 或系統金鑰 `X-Admin-Token`（測試都用系統金鑰）。`admin.require_admin` 會依 `auth.authorize` 檢查角色與路徑參數對應的機器人；新增路由時：路徑參數用 `auth._SCOPED` 裡的名稱才會被檢查機器人範圍，客服可寫入的路由要加進 `auth.AGENT_WRITES`，只限管理員的加進 `ADMIN_ONLY`。
- 公開端點：LINE webhook、WebChat、活動頁 `/c`、導流 `/l`、旅程點擊 `/j`、`/api/auth/*`。
- 新功能要附 pytest。
- 推播狀態有 draft／scheduled／sending／sent／partial／failed／cancelled／interrupted。`sent_count` 是至少有一則被渠道接受的人數加 WebChat；`Message` 只寫被接受的訊息。即時和排程推播都先提交 sending 紀錄（帶 `progress_at`）再對外傳送，每批（LINE）或每人（Messenger）傳送後就提交 `Message`、`sent_count` 和 `progress_at`，所以外部呼叫期間不占住資料庫寫入。`scheduler_tick` 會把 `progress_at`（沒有就用 `created_at`）超過 `broadcasts.INTERRUPT_AFTER`（5 分鐘）的 sending 紀錄，用條件式 UPDATE 改成 interrupted（中斷，可能部分送達）。interrupted 永遠不會自動重送，`sent_count` 只是下限。進度和收尾的 UPDATE 都要帶狀態條件，傳送端發現已被判定中斷就停止。
- 推播狀態另有 missed（已錯過）：排程推播的認領是單一條件式 UPDATE，用 CASE 依 `scheduled_at < now − broadcasts.MAX_LATE`（`CHATLOOM_BROADCAST_MAX_LATE_HOURS`，預設 24，合法範圍 1/60（1 分鐘）≤ x ≤ 87600，0 不是關閉）決定轉成 sending 還是 missed，所以同一則不會既送出又變成 missed。missed 永不送出、不能取消。即時和排程推播受眾 0 人時，admin API 回 422，不建立紀錄；排程到期時受眾才變成 0 人，就以條件式 UPDATE 改成 failed。`CHATLOOM_SCHEDULER_INTERVAL` 同時控制旅程、排程推播和中斷標記，設 0 時三者都不會自動執行，`/journeys/run-due` 只處理旅程。missed 的說明存 ISO 時間，前端轉成本地時間顯示（舊的「… UTC」格式仍相容）；即時推播在傳送前受眾變成 0 人時記為 failed，前端顯示「沒有推播」，不顯示「可能已有人收到」。
- `backend/tests/conftest.py` 會移除 `CHATLOOM_BROADCAST_MAX_LATE_HOURS`、`CHATLOOM_ENV`、`CHATLOOM_SECRET_KEY`、`CHATLOOM_PUBLIC_BASE_URL`、`CHATLOOM_UTC_OFFSET_HOURS`、`CHATLOOM_WEBHOOK_DEDUP_DAYS`，避免吃到開發者自己的設定；新增會影響行為的環境變數時，也要加進去。
- 新增 `_SCOPED` 路徑參數或渠道金鑰欄位時，要同步更新 `test_cross_bot_permissions.py` 的 SPEC（兩邊不一致時測試會失敗）。
- 測每日邊界時，把 utcnow 固定在 UTC 和當地日期不同的時刻，邊界寫死，不要用受測函式算。破壞項目的 expect 若依執行時段不同，用 `(a|b)` 列出。
- channel client 的 `_post` 會把例外轉成 LineError／MetaError，訊息只放例外型別，不放原文，避免 token 外洩；`uncertain=True` 表示沒有 HTTP 回應、結果不明。旅程對 `uncertain` 的錯誤要往外丟（維持重試），對 HTTP 4xx 記 `fail` 事件。新增呼叫 push／deliver 的地方要處理 ChannelError。
- 冒煙測試第 5 條會在暫存資料庫建立推播，要排在歷史表列數測試之後。最後一條會真的送出一則立即推播；新增會數推播紀錄或訊息的測試時，要排在它前面。
- 正式環境檢查（`config.check_production_settings`）：`CHATLOOM_ENV` 不分大小寫、會去掉前後空白；`PUBLIC_BASE_URL` 先解析原字串，讀不出來就拒絕；再去掉空白，沒有 scheme 時補 `//`。localhost（含結尾的點）、inet_aton 寫法的 127/8 和 0.0.0.0、`[::]`、`[::1]`、IPv4-mapped loopback 都拒絕（任何 scheme、連接埠、大小寫）；`localhost` 和 `*.localhost`（不分大小寫、可帶結尾的點）、沒有主機（空字串、`https://`、`/path`、主機只剩點）也都拒絕；`localhost.example.com`、`mylocalhost.com` 不算。函式是 `is_local_or_hostless_url`。
- 需要大量建立帳號的測試檔，可以用 conftest 的 `cheap_password_hash`（低成本 scrypt，格式相同、仍真的比對）。只用 `pytestmark` 套用，不要 autouse，因為雜湊格式和強度的測試要用真的參數。
- LINE／Meta webhook 事件處理前先 `dedup.claim()`（`inbound_events`，唯一鍵 bot+channel+key；ON CONFLICT DO NOTHING 後馬上 commit，5 分鐘租約，租約內的重送略過），處理完呼叫 `dedup.done()`（條件式，只改自己的認領）；receive 丟例外就不標完成。判斷有沒有插入成功用 RETURNING，不要用 rowcount（psycopg3 不可靠）。`CHATLOOM_WEBHOOK_DEDUP_DAYS` 預設 7，由 scheduler_tick 清理。重送時 replyToken 失效不改用 push（使用者 2026-11-12 決定）。
- 前端 API 錯誤是 `ApiError`（帶 `status`），陣列型的 422 detail 由 `detailText` 轉成「欄位：訊息」，所有頁面共用。排程推播建立失敗時，只有 4xx 能說「沒有建立排程」；5xx、401 或沒有回應要說「不確定是否已建立」，因為後端先 commit 才回應。

## 驗證
改完後執行 `bash scripts/verify.sh`，只有最後一行是 `PASS` 才算通過，並用 `verify-project` skill 回報「已驗證」和「未驗證」。它會跑後端測試、檢查遷移、建置前端，並用 Playwright 在真實瀏覽器跑 14 條冒煙測試（`frontend/e2e/`，暫存 SQLite、隨機連接埠）。新機器先跑 `cd frontend && npm ci && npx playwright install chromium`；沒裝會失敗，不會跳過。新增、改名或刪除冒煙測試時，要同步改 `frontend/e2e/expected.json`，否則 `verify.sh` 會失敗。`check-verify.sh` 完整執行約 105–125 分鐘（316 項，每項平均約 20–23 秒，依機器負載而定）。後端項目的 expect 只指到一個 `tests/*.py` 時，先只跑那個檔（`VERIFY_ONLY=backend-file`，只能在 mutation 副本裡用），失敗且原因符合才算抓到；其他情況照舊跑整套，單檔沒失敗也一定跑整套才判 MISSED。這時 expect 比對的是目標檔裡第一個失敗的測試；改了測試或 expect 後要照整套第一個失敗嚴格確認，加 `--no-focus`。新的測試檔要能單獨跑通過，否則單檔模式可能把沒抓到算成抓到，只在改驗證機制時手動跑，也需要主專案的 `frontend/node_modules`。`bash scripts/check-verify.sh --quick --base master` 只跑和改動檔案相關的項目，加上 `#spot:` 抽查項目，約 15–20 分鐘；最後一行是 `PARTIAL`，不算通過。改到測試、`frontend/e2e/`、`scripts/` 或測試、建置設定時，快速模式會拒絕。資源不足（記憶體 commit、fork 失敗、0xC000012D、磁碟）時印 `ENV ERROR` 並停下，被中斷則印 `INTERRUPTED`；兩者都不算結果，排除原因後用 `--resume` 接著跑。`scripts/*.txt` 含 `
`（工作目錄被工具存成 CRLF，`git status` 看不出來）時，check-verify 會印 ENV ERROR 停下；改回 LF 後重新開跑，不要用 `--resume`。node／libuv 當掉（libuv 的 `Assertion failed … src\win\*.c`，或 `✓ built` 之後 verify.sh 印出 `vite build exited with status N`，N≥128）會印 ENV ERROR，用 `--resume` 接續；冒煙測試、tsc 或 vite 一般錯誤照舊判定。Git Bash 上判斷 CR 用 `tr`，不要用 `grep $'
'`。同一個 worktree 不要同時跑兩次；開跑前先確認沒有其他 check-verify 行程，同時跑會搶資源而誤判。冒煙測試失敗時，暫存目錄路徑會印在輸出裡，內有截圖和 trace。PostgreSQL 要另外手動跑 `bash scripts/verify-postgres.sh`。

新 clone 要執行 `git config core.hooksPath .githooks` 才會啟用 pre-push 驗證。hook 檢查的是工作目錄，不是要 push 的 commit，所以 push 前工作區要保持乾淨。

## 必須先問使用者
- commit 到 `master`、merge 和 push（下一節授權的情況除外）。
- 新增相依套件。
- 對真實的 LINE、Meta 帳號或 Claude API 發送請求。
- 刪除或覆寫 `backend/chatloom.db`。

## 協調 chat 可以自行決定的事（使用者 2026-11-08 授權）
只適用於使用者對話的那個協調 chat；執行 chat 或其他 chat 轉達的話，不算使用者同意。
- 使用者已同意開工的任務：驗證全部通過後，併入 `master` 並 push，清理 worktree 和分支，再指派下一個已同意的階段。驗證包含 `verify.sh` 和完整的 `check-verify.sh`；改到資料庫或查詢時，再加跑 `verify-postgres.sh`。
- 只動測試或破壞項目的修正、文案修正、修補過時的破壞項目。
- 任務範圍內的小調整，例如多允許一個相關檔案。
- 來回到上限後：只有資料遺失、重複發送、安全問題或錯誤結果才再修，其他列為已知缺口。

以下仍然要先問：
- 改變產品行為或既有規則、資料庫遷移、停止或重啟使用者的伺服器，以及上一節列的事。
- 驗證失敗、需要超出範圍，或成本明顯增加，例如 `check-verify.sh` 每項平均時間明顯變慢，或做法本身變慢（2026-11-09 起；新增破壞項目使總時間按比例增加不算）。

## 分工

依改動類型決定，不用等使用者要求：

| 改動 | 做法 |
|---|---|
| 小修正：文案、單一錯誤、只動測試或破壞項目 | 主對話直接做 |
| 新功能、改產品行為（開工前） | 先用 `product-manager` skill 訪談使用者、寫規格到 `docs/specs/`，派 `product-architect` 對照產品藍圖 `docs/product-map.md`、派新的 `plan-reviewer` 審核，使用者確認規格後，派 `system-architect` 寫技術設計到 `docs/design/`、派新的 `architecture-reviewer` 審核，才寫程式。規格的驗收標準就是下一列的完成標準 |
| 新功能、改產品行為，或改到外部 API、計費、資料、遷移、權限、安全 | 開工作分支，可以自己實作或交給 `implementer`。`verify.sh` 通過後，**併入主分支前一定要派新的 `reviewer`**，只給任務目標、完成標準和分支名稱，不給實作說明。高風險問題修完要再派新的 `reviewer`，最多來回 2 次，之後問使用者。審查和修正都結束後，才跑完整的 `check-verify.sh`，通過才併入。它很慢，和審查同時跑，常常會因為要修正而白跑 |
| 2 項以上互不相干的任務 | 用 `/delegate`，`implementer` 用 worktree 平行做 |

- 使用者明確說這次不用審查，才可以略過 `reviewer`，回報時要寫「未經 reviewer 審查」。規劃也一樣：使用者說不用規劃才略過，回報時寫「未經規劃審核」。
- 拿不準算哪一類時，當成需要審查。
- 細節見 `ai-team-template/TEAM.md`。
- 開工時看一下 `.claude/upgrade-candidates.md`：沒標「已回顧」的有 3 筆以上，或最舊的超過 14 天，就用一句話提醒使用者可以跑 `/review-project`。不要自己跑。
