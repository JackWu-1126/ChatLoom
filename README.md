# ChatLoom（暫名）

對話式行銷與客服平台：視覺化機器人腳本、WebChat、LINE 官方帳號、標籤受眾、分眾推播、即時客服。
功能參考自公開產品調查（見 [docs/REFERENCE_INVENTORY.md](docs/REFERENCE_INVENTORY.md)），名稱、介面與程式皆為原創。開發進度見 [docs/ROADMAP.md](docs/ROADMAP.md)。

## 架構

```
backend/   FastAPI + SQLAlchemy + SQLite
  app/engine.py          腳本引擎（節點圖 → 回覆訊息）
  app/conversation.py    收訊、記錄、真人/機器人切換、主動送訊
  app/ai.py              AI 客服：檢索知識 → Claude 結構化回答 → 防鬼打牆／貼標／紀錄
  app/knowledge.py       知識庫 BM25 檢索與文件切段
  app/campaigns.py       行銷套件：抽獎、集點、簽到、序號、邀請、問卷、發獎
  app/journeys.py        用戶旅程：觸發、條件、等待、推送、A/B、背景排程器
  app/links.py           導流連結與來源歸因
  app/routers/growth.py  旅程／導流／數據報表 API，/l/{code} 與 /j/... 跳轉
  app/static/campaign.*  顧客端手機活動頁（/c/{id}）
  app/channels/line.py   LINE Messaging API（簽章、reply/push/multicast）
  app/channels/meta.py   Messenger／Instagram（Meta Send API、webhook 簽章）
  app/assignment.py      客服指派（手動／輪流／最不忙、值班時段）
  migrations/            Alembic 資料庫遷移
  app/auth.py            登入、密碼、角色與機器人權限檢查
  app/routers/admin.py   後台 API（需登入；require_admin 統一檢查權限）
  app/routers/accounts.py 登入、首次設定、帳號管理
  app/routers/public.py  LINE webhook、WebChat API
  app/static/widget.js   嵌入網站的聊天視窗
frontend/  React + Vite + TypeScript + React Flow（後台）
```

部署到正式環境（Docker、PostgreSQL、HTTPS）見 [docs/DEPLOY.md](docs/DEPLOY.md)。

## 本機執行

```bash
# 後端（第一次）
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt

# 後端（每次）
.venv\Scripts\python -m uvicorn app.main:app --reload --port 8000

# 前端開發模式（另一個終端機）
cd frontend
npm install
npm run dev        # http://localhost:5173
```

或先 `npm run build`，後端會直接在 http://localhost:8000 提供後台。

第一次開啟後台會要求建立管理員帳號，需要輸入管理金鑰（預設 `dev-admin-token`）。之後用 Email＋密碼登入，在「帳號管理」新增行銷或客服帳號。管理金鑰仍可在登入頁「改用系統管理金鑰登入」使用，擁有全部權限。

| 角色 | 可以做的事 |
|---|---|
| 管理員 | 所有機器人與功能、新增／刪除機器人、LINE 金鑰、帳號管理 |
| 行銷 | 被指派的機器人：腳本、AI、推播、行銷套件、旅程、導流、報表、渠道設定（LINE 金鑰除外） |
| 客服 | 被指派的機器人：即時客服回覆與轉接、貼標、註記、核銷獎品、發點；其他只能查看 |

## 環境變數

| 變數 | 用途 | 預設 |
|---|---|---|
| `CHATLOOM_ADMIN_TOKEN` | 後台管理金鑰，**對外公開前一定要改** | `dev-admin-token` |
| `CHATLOOM_PUBLIC_BASE_URL` | LINE 可連到的公開網址（顯示 webhook 與嵌入碼用） | `http://localhost:8000` |
| `CHATLOOM_DATABASE_URL` | SQLAlchemy 連線字串 | `sqlite:///backend/chatloom.db` |
| `ANTHROPIC_API_KEY` | AI 客服用的 Claude API key（後台可為個別機器人另填） | 無 |
| `CHATLOOM_AI_MODEL` | 機器人沒指定模型時用的 Claude 模型 | `claude-sonnet-5-5` |
| `CHATLOOM_SECRET_KEY` | 活動頁連結的簽章金鑰，**對外公開前一定要改** | `dev-secret-key` |
| `CHATLOOM_UTC_OFFSET_HOURS` | 每日次數、簽到換日、旅程「指定時刻」的時區 | `8`（台灣） |
| `CHATLOOM_SCHEDULER_INTERVAL` | 背景排程器幾秒檢查一次。**同時控制**旅程、排程推播和「中斷」標記；設 0 就全部不會自動執行（啟動時會印出警告）。`/api/admin/journeys/run-due` 只處理旅程，不處理排程推播和中斷標記 | `15` |
| `CHATLOOM_BROADCAST_MAX_LATE_HOURS` | 排程推播的時間過了超過這麼多小時還沒送出（例如服務停機），就不再送出，改標「已錯過」（不會自動重送，也不能取消，需要的話請重新建立）。剛好等於上限仍會送出。合法範圍：大於 0、最小 1 分鐘（約 `0.0167` 小時）且不超過 `87600`（10 年）的數字，可以是小數；**不能用 0 關閉**（0 會讓幾乎所有排程推播變成已錯過），不合法的值會讓程式啟動失敗 | `24` |
| `CHATLOOM_WEBHOOK_DEDUP_DAYS` | LINE、Messenger／Instagram 重送同一個事件時只處理一次（只回覆一次、腳本／旅程／活動只走一次）：每個事件的識別碼（LINE 的 `webhookEventId`、Meta 的 `mid`）會記在 `inbound_events`，保留這麼多天後由排程器清除。沒有識別碼的事件不去重。處理中斷（例外）的事件，5 分鐘後的重送會補處理；5 分鐘內的重送一律略過。合法範圍：大於 0、不超過 `36500` 的數字，可以是小數；不合法的值會讓程式啟動失敗 | `7` |
| `CHATLOOM_META_GRAPH_VERSION` | Messenger／Instagram 用的 Graph API 版本（約兩年過期一次） | `v26.0` |
| `CHATLOOM_ENV` | 設為 `production`（不分大小寫、忽略前後空白）時，拒絕使用開發預設金鑰，也拒絕公開網址的主機是 localhost、任何 `*.localhost`（如 `app.localhost`，依 RFC 6761 會解析到本機）、127.0.0.1、::1，或網址沒有主機（空白、`https://`、`/path`、主機只剩點）（含 127.0.0.0/8、127.1、2130706433、0x7f.0.0.1 等簡寫、0.0.0.0、::、::ffff:127.0.0.1、結尾帶點） | `development` |
| `CHATLOOM_AUTO_MIGRATE` | 啟動時自動執行資料庫遷移（0＝關閉） | `1` |

## 串接 LINE

1. LINE Developers 建立 Messaging API channel。
2. 本機開發：`ngrok http 8000`，把 https 網址設為 `CHATLOOM_PUBLIC_BASE_URL` 後重啟後端。
3. 後台「渠道設定」貼上 Channel secret 與 Channel access token。
4. 複製 Webhook URL 到 LINE Developers，開啟 Use webhook，按 Verify。
5. LINE Official Account Manager 關閉「自動回應訊息」。

## 測試

```bash
cd backend
.venv\Scripts\python -m pytest -q
```

## 腳本節點

| 節點 | 行為 |
|---|---|
| 開始 | 腳本入口 |
| 訊息 | 文字、圖片、按鈕（回覆按鈕會暫停等點擊；可點擊貼標；也可是外部連結） |
| 提問 | 等用戶輸入，可檢查格式，存到參數 |
| 貼標籤 / 設定參數 | 更新用戶資料 |
| 條件分流 | 依標籤或參數走不同出口 |
| 隨機分流 | 依權重隨機（抽籤、隨機文案） |
| 轉真人客服 | 對話進入即時客服「等待中」，機器人暫停 |
| 跳到其他腳本 | 串接子腳本 |
| AI 回答 | 之後的文字由 AI 依知識庫回答（關鍵字仍優先）；AI 轉真人或答不出達上限時走「AI 無法處理時」出口 |
| 行銷活動 | 問卷：在聊天中逐題提問，完成後走「下一步」；其他活動：傳出連結按鈕開啟手機活動頁 |

## 行銷套件

後台「行銷套件」建立活動：問卷、輪盤、刮刮樂、集點卡、每日簽到、序號兌換、好友邀請。每個活動有設定、獎項、報表（含 CSV 匯出）、得獎名單（核銷）。
顧客透過腳本的「行銷活動」節點拿到連結 `/c/{id}?t=簽章`，不需要登入或 LIFF。
聊天指令：「邀請碼 XXXX」「集點 XXXX」「序號 XXXX」。集點 QR 與邀請連結會開啟 LINE 並預先填好指令，需在「渠道設定」填 LINE Basic ID。
獎品類型：一般（顯示說明）、序號（從序號池發）、點數（加到集點卡）、銘謝惠顧。得獎時同時把獎品傳到聊天室。

## 用戶旅程、導流、數據

- **用戶旅程**：事件觸發後自動執行的序列，可以等待數小時／數天、依條件分流、A/B 分組（沒接下一步的分支是控制組）、推送訊息或執行腳本。推送的連結按鈕會經過 `/j/...` 記錄點擊。設定「轉換目標」標籤後，用戶在旅程中被貼上該標籤即算轉換。後端的排程器隨伺服器啟動，**伺服器要一直開著，排定的推送才會送出**。
- **導流工具**：短網址 `/l/{代碼}` 與 QR。LINE 會開啟聊天室並預填「訊息 #代碼」，送出後記錄來源；WebChat 會開啟網站並帶 `?cl_ref=代碼`。
- **數據報表**：用戶指標、每日趨勢、來源與渠道、互動熱點（回覆按鈕點擊率與斷點）、客服報表（轉真人次數、首次回覆時間）。

## AI 客服

後台「AI 客服」：設定（開關、模型、金鑰、品牌語氣、防鬼打牆、AI 貼標）、知識庫、測試面板、分析。
流程：知識庫 BM25 取前 6 段 → Claude 回傳 JSON（answer / unknown / handoff、引用 id、標籤）→ 套用自訂答案、連續答不出轉真人、貼標，並寫入 `ai_logs`。
Claude API 連線失敗時：有預設回覆腳本就執行它，沒有就轉真人客服。
請求使用 effort `low`，Opus 5.5 / Sonnet 5.5 會開啟伺服器端 refusal fallback（`fallbacks: "default"`）。

文字中可用 `{{name}}`、`{{param.欄位}}`。
