import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, FlowSummary } from "../api";
import { useBot, useMe } from "../App";
import { useLoad } from "../useLoad";
import { AssignCard } from "./ServiceSettings";
import { MetaCard } from "./MetaCard";

export default function SettingsPage() {
  const { bot, reloadBot } = useBot();
  const isAdmin = useMe().role === "admin";
  const navigate = useNavigate();
  const [flows] = useLoad<FlowSummary[]>(`/bots/${bot.id}/flows`);
  const [name, setName] = useState(bot.name);
  const [secret, setSecret] = useState("");
  const [token, setTokenValue] = useState("");
  const [basicId, setBasicId] = useState(bot.line_basic_id);
  const [status, setStatus] = useState("");

  useEffect(() => setName(bot.name), [bot.name]);
  useEffect(() => setBasicId(bot.line_basic_id), [bot.line_basic_id]);

  const patch = async (body: Record<string, unknown>, done = "已儲存") => {
    try {
      await api(`/bots/${bot.id}`, "PATCH", body);
      await reloadBot();
      setStatus(done);
    } catch (e) {
      setStatus(e instanceof Error ? e.message : String(e));
    }
  };

  const copy = (text: string) => navigator.clipboard?.writeText(text).then(() => setStatus("已複製"));

  return (
    <div className="stack">
      <h1>渠道設定</h1>
      {status && <p className="muted">{status}</p>}
      <div className="grid-2">
        <form className="card stack" onSubmit={(e) => { e.preventDefault(); patch({ name }); }}>
          <h2>基本資料</h2>
          <label className="field"><span>機器人名稱（WebChat 標題）</span><input value={name} onChange={(e) => setName(e.target.value)} required /></label>
          <label className="field">
            <span>歡迎腳本（加好友或第一次開啟 WebChat）</span>
            <select value={bot.welcome_flow_id ?? ""} onChange={(e) => patch({ welcome_flow_id: e.target.value ? Number(e.target.value) : null })}>
              <option value="">不回覆</option>
              {flows?.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
            </select>
          </label>
          <label className="field">
            <span>預設回覆腳本（沒有符合任何關鍵字時）</span>
            <select value={bot.fallback_flow_id ?? ""} onChange={(e) => patch({ fallback_flow_id: e.target.value ? Number(e.target.value) : null })}>
              <option value="">不回覆</option>
              {flows?.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
            </select>
          </label>
          <button className="btn primary">儲存名稱</button>
        </form>

        <form
          className="card stack"
          onSubmit={(e) => {
            e.preventDefault();
            const body: Record<string, string> = {};
            if (secret) body.line_channel_secret = secret.trim();
            if (token) body.line_access_token = token.trim();
            patch(body, "LINE 設定已儲存").then(() => { setSecret(""); setTokenValue(""); });
          }}
        >
          <h2>LINE 官方帳號</h2>
          <ol className="small muted" style={{ paddingLeft: 18, margin: 0 }}>
            <li>到 LINE Developers 建立 Messaging API channel（連結你的官方帳號）。</li>
            <li>貼上 Basic settings 的 Channel secret，以及 Messaging API 的 Channel access token（long-lived）。</li>
            <li>把下方 Webhook URL 填到 LINE Developers，開啟「Use webhook」，並在 LINE Official Account Manager 關閉「自動回應訊息」。</li>
          </ol>
          {isAdmin ? (
            <>
              <label className="field">
                <span>Channel secret {bot.line_channel_secret_set && "（已設定，留空則不變）"}</span>
                <input type="password" value={secret} onChange={(e) => setSecret(e.target.value)} autoComplete="off" />
              </label>
              <label className="field">
                <span>Channel access token {bot.line_access_token_set && "（已設定，留空則不變）"}</span>
                <input type="password" value={token} onChange={(e) => setTokenValue(e.target.value)} autoComplete="off" />
              </label>
              <button className="btn primary" disabled={!secret && !token}>儲存 LINE 設定</button>
            </>
          ) : (
            <p className="muted small">
              LINE 金鑰：{bot.line_channel_secret_set && bot.line_access_token_set ? "已設定" : "尚未設定"}（只有管理員可以修改）
            </p>
          )}
          <div className="field">
            <span>LINE Basic ID（例如 @abc1234，在 LINE Official Account Manager 帳號設定可查到；集點 QR 與好友邀請會用到）</span>
            <div className="row">
              <input className="grow" value={basicId} onChange={(e) => setBasicId(e.target.value)} placeholder="@abc1234" aria-label="LINE Basic ID" />
              <button type="button" className="btn" onClick={() => patch({ line_basic_id: basicId.trim() }, "Basic ID 已儲存")}>儲存</button>
            </div>
          </div>
          <div className="field">
            <span>Webhook URL（需為 LINE 可連到的 https 網址，本機開發可用 ngrok，並設定 CHATLOOM_PUBLIC_BASE_URL）</span>
            <div className="row">
              <div className="code grow">{bot.line_webhook_url}</div>
              <button type="button" className="btn small" onClick={() => copy(bot.line_webhook_url)}>複製</button>
            </div>
          </div>
        </form>

        <MetaCard />

        <div className="card stack">
          <h2>WebChat 網站對話</h2>
          <p className="muted small">把這段程式碼貼到網站的 &lt;/body&gt; 前，右下角就會出現聊天視窗。</p>
          <div className="code">{bot.webchat_snippet}</div>
          <div className="row">
            <button className="btn small" onClick={() => copy(bot.webchat_snippet)}>複製程式碼</button>
            <a className="btn small" href={`/webchat/demo/${bot.id}`} target="_blank" rel="noreferrer">開啟測試頁 ↗</a>
          </div>
        </div>

        <AssignCard />

        {isAdmin && <div className="card stack">
          <h2>刪除機器人</h2>
          <p className="muted small">會刪除所有腳本、用戶、標籤與對話紀錄，無法復原。</p>
          <button
            className="btn danger"
            onClick={async () => {
              if (!confirm(`確定刪除「${bot.name}」與所有資料？`)) return;
              await api(`/bots/${bot.id}`, "DELETE");
              await reloadBot();
              navigate("/");
            }}
          >
            刪除「{bot.name}」
          </button>
        </div>}
      </div>
    </div>
  );
}
