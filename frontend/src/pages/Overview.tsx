import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { useBot } from "../App";
import { useLoad } from "../useLoad";

interface Stats {
  contacts: number;
  waiting: number;
  messages: number;
}

export default function Overview() {
  const { bot } = useBot();
  const [stats] = useLoad<Stats>(`/bots/${bot.id}/stats`, 10000);
  const lineReady = bot.line_access_token_set && bot.line_channel_secret_set;

  return (
    <div className="stack">
      <h1>{bot.name}</h1>
      <div className="grid-2">
        <div className="card">
          <div className="muted small">訂閱用戶</div>
          <div className="stat">{stats?.contacts ?? "–"}</div>
        </div>
        <div className="card">
          <div className="muted small">等待真人客服</div>
          <div className="stat">{stats?.waiting ?? "–"}</div>
          {!!stats?.waiting && <Link to={`/bots/${bot.id}/inbox`}>前往即時客服 →</Link>}
        </div>
        <div className="card">
          <div className="muted small">累計訊息</div>
          <div className="stat">{stats?.messages ?? "–"}</div>
        </div>
      </div>
      <div className="card stack">
        <h2>開始設定</h2>
        <Step done={!!bot.welcome_flow_id} to="flows">編輯歡迎腳本：用戶第一次開啟對話時看到的內容</Step>
        <Step done={false} to="triggers">設定關鍵字回覆，例如「營業時間」「門市」</Step>
        <Step done={lineReady} to="settings">串接 LINE 官方帳號（Channel secret、Access token、Webhook）</Step>
        <div className="row">
          <a className="btn" href={`/webchat/demo/${bot.id}`} target="_blank" rel="noreferrer">
            開啟 WebChat 測試頁 ↗
          </a>
        </div>
      </div>
    </div>
  );
}

function Step({ done, to, children }: { done: boolean; to: string; children: ReactNode }) {
  const { bot } = useBot();
  return (
    <div className="row">
      <span aria-hidden>{done ? "✅" : "⬜"}</span>
      <Link to={`/bots/${bot.id}/${to}`}>{children}</Link>
    </div>
  );
}
