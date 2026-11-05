import { useState } from "react";
import { api } from "../api";
import { useBot, useMe } from "../App";

/** Settings card: Facebook Messenger + Instagram Direct through one Facebook Page and Meta app. */
export function MetaCard() {
  const { bot, reloadBot } = useBot();
  const isAdmin = useMe().role === "admin";
  const [token, setToken] = useState("");
  const [secret, setSecret] = useState("");
  const [status, setStatus] = useState("");
  const ready = bot.meta_page_token_set && bot.meta_app_secret_set;

  const copy = (text: string) => navigator.clipboard?.writeText(text).then(() => setStatus("已複製"));

  return (
    <form
      className="card stack"
      onSubmit={async (e) => {
        e.preventDefault();
        const body: Record<string, string> = {};
        if (token) body.meta_page_token = token.trim();
        if (secret) body.meta_app_secret = secret.trim();
        try {
          await api(`/bots/${bot.id}`, "PATCH", body);
          await reloadBot();
          setToken("");
          setSecret("");
          setStatus("Meta 設定已儲存");
        } catch (err) {
          setStatus(err instanceof Error ? err.message : String(err));
        }
      }}
    >
      <div className="row">
        <h2 className="grow" style={{ margin: 0 }}>Messenger／Instagram</h2>
        <span className={ready ? "badge open" : "badge"}>{ready ? "已設定" : "未設定"}</span>
      </div>
      <ol className="small muted" style={{ paddingLeft: 18, margin: 0 }}>
        <li>在 Meta for Developers 建立 App，加入 Messenger（要接 IG 再加 Instagram），連結你的 Facebook 粉絲專頁；IG 需為專業帳號並連到該粉專。</li>
        <li>產生粉專的 Page access token，連同 App 的 App secret 貼到下方。</li>
        <li>Webhook 填下方網址與驗證權杖，訂閱 messages、messaging_postbacks（Instagram 也訂閱 messages）。</li>
        <li>上線前需通過 Meta 的 App 審查（pages_messaging、instagram_manage_messages）。開發模式下只有 App 角色成員能測試。</li>
      </ol>
      {isAdmin ? (
        <>
          <label className="field">
            <span>Page access token {bot.meta_page_token_set && "（已設定，留空則不變）"}</span>
            <input type="password" value={token} onChange={(e) => setToken(e.target.value)} autoComplete="off" />
          </label>
          <label className="field">
            <span>App secret {bot.meta_app_secret_set && "（已設定，留空則不變）"}</span>
            <input type="password" value={secret} onChange={(e) => setSecret(e.target.value)} autoComplete="off" />
          </label>
          <button className="btn primary" disabled={!token && !secret}>儲存 Meta 設定</button>
        </>
      ) : (
        <p className="muted small">金鑰只有管理員可以修改。</p>
      )}
      <div className="field">
        <span>Callback URL（需為 https，本機可用 ngrok 並設定 CHATLOOM_PUBLIC_BASE_URL）</span>
        <div className="row">
          <div className="code grow">{bot.meta_webhook_url}</div>
          <button type="button" className="btn small" onClick={() => copy(bot.meta_webhook_url)}>複製</button>
        </div>
      </div>
      <div className="field">
        <span>驗證權杖（Verify token）</span>
        <div className="row">
          <div className="code grow">{bot.meta_verify_token}</div>
          <button type="button" className="btn small" onClick={() => copy(bot.meta_verify_token)}>複製</button>
        </div>
      </div>
      <p className="muted small">Meta 規定：顧客最後一則訊息後 24 小時內才能主動推播。超過時間的推播、旅程訊息可能被拒絕，報表中會顯示未送達人數。</p>
      {status && <p className="muted small" role="status">{status}</p>}
    </form>
  );
}
