# 部署 ChatLoom

這份說明把 ChatLoom 部署到一台自己的 Linux 主機（雲端 VM 即可）。整套服務用 Docker Compose 跑三個容器：

| 服務 | 用途 |
|---|---|
| `db` | PostgreSQL 16，資料存在 `pgdata` volume |
| `app` | ChatLoom（後台＋API＋旅程排程器），啟動時自動執行資料庫遷移 |
| `caddy` | 對外的 80／443，自動申請與更新 HTTPS 憑證 |

## 需要準備

- 一台有公開 IP 的主機，已安裝 Docker（含 Compose）。2 vCPU／2 GB RAM 就夠一般用量。
- 一個網域，例如 `chat.example.com`，A 紀錄指向主機 IP。
- 防火牆開放 80 與 443。

## 第一次部署

```bash
git clone <你的 repo> chatloom && cd chatloom
cp .env.example .env
```

編輯 `.env`：

| 變數 | 說明 |
|---|---|
| `DOMAIN` | 網域，例如 `chat.example.com` |
| `CHATLOOM_PUBLIC_BASE_URL` | `https://` 加上同一個網域，不要結尾斜線 |
| `POSTGRES_PASSWORD`、`CHATLOOM_ADMIN_TOKEN`、`CHATLOOM_SECRET_KEY` | 各填一組長隨機字串（`python -c "import secrets; print(secrets.token_urlsafe(32))"`） |
| `ANTHROPIC_API_KEY` | AI 客服用，可留空、改在後台為每個機器人設定 |

```bash
docker compose up -d --build
docker compose logs -f app   # 看到 Application startup complete 即完成
```

打開 `https://你的網域`，用 `CHATLOOM_ADMIN_TOKEN` 建立第一個管理員帳號。

> 正式環境（`CHATLOOM_ENV=production`，compose 已設定）若管理金鑰、簽章金鑰仍是開發預設值，或公開網址的主機是本機位址（localhost、任何 `*.localhost` 名稱、127.0.0.0/8 任何位址與 127.1、2130706433、0x7f.0.0.1 等簡寫、0.0.0.0、::、::1 完整寫法、::ffff:127.0.0.1、結尾帶點；http、https、無 scheme、有無連接埠都算；`localhost.example.com`、`mylocalhost.com` 這種正式網域不受影響），或公開網址沒有主機（空白、`https://`、`/path`、`http://./`），app 會拒絕啟動並在 log 中列出要改的設定。
> `CHATLOOM_SECRET_KEY` 用來簽活動頁連結與 Meta 驗證權杖，**設定後不要再改**，否則已發出的活動連結、已設定的 Meta webhook 會失效。

## 串接渠道

在後台「渠道設定」複製各渠道的 webhook 網址（都會是 `https://你的網域/...`）：

- **LINE**：Webhook URL 貼到 LINE Developers，開啟 Use webhook。
- **Messenger／Instagram**：Callback URL 與驗證權杖貼到 Meta App 的 Webhooks，訂閱 `messages`、`messaging_postbacks`。正式對外前需通過 Meta App 審查。
- **WebChat**：把嵌入碼貼到網站。

## 更新版本

```bash
git pull
docker compose up -d --build
```

新版本的資料庫遷移會在 app 啟動時自動執行（`alembic upgrade head`）。

## 備份與還原

```bash
# 備份
docker compose exec -T db pg_dump -U chatloom -Fc chatloom > chatloom-$(date +%F).dump
# 還原（會覆蓋現有資料）
docker compose exec -T db pg_restore -U chatloom -d chatloom --clean --if-exists < chatloom-2026-11-02.dump
```

建議用 cron 每天備份，並把檔案複製到主機以外的地方。

## 規模與效能

- `WEB_CONCURRENCY`（預設 2）控制 app 的 worker 數。每個 worker 都會跑旅程排程器；旅程以 `SELECT … FOR UPDATE SKIP LOCKED` 逐筆認領，多個 worker 不會重複推送。
- 想把排程器獨立出來，可以再加一個 app 服務、設 `CHATLOOM_SCHEDULER_INTERVAL=15`，並把網頁服務設為 `0`。
- webhook 重送去重：LINE、Messenger／Instagram 重送同一個事件時只處理一次，已處理的事件識別碼記在 `inbound_events`，由排程器清除超過 `CHATLOOM_WEBHOOK_DEDUP_DAYS`（預設 7）天的紀錄；排程器關閉（`CHATLOOM_SCHEDULER_INTERVAL=0`）的環境不會清除，資料表會慢慢變大。

## 從本機 SQLite 搬到 PostgreSQL

本機開發用的 `backend/chatloom.db` 不會自動搬到正式環境。如果要保留測試資料，最簡單的方式是在正式環境重新建立機器人與腳本；需要完整搬移時再另外處理。

## 開發者：資料庫遷移

結構有變更時，在 `backend` 執行：

```bash
.venv\Scripts\alembic revision --autogenerate -m "說明這次的變更"
.venv\Scripts\alembic upgrade head
.venv\Scripts\alembic check      # 確認模型與資料庫一致
```

測試也可以跑在 PostgreSQL 上：

```bash
docker run -d --rm --name pgtest -e POSTGRES_PASSWORD=test -e POSTGRES_DB=t -p 55432:5432 postgres:16-alpine
set CHATLOOM_TEST_DATABASE_URL=postgresql+psycopg://postgres:test@localhost:55432/t
.venv\Scripts\python -m pytest -q
```
