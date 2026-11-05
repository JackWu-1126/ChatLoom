import { useState } from "react";
import { Link } from "react-router-dom";
import { Analytics, Hotspot, ServiceReport } from "../api";
import { useBot } from "../App";
import { CHANNEL_LABEL } from "../components";
import { useLoad } from "../useLoad";
import { AgentTable } from "./ServiceSettings";

const pct = (n: number) => `${Math.round(n * 100)}%`;
const SOURCE_LABEL: Record<string, string> = { flow: "腳本", ai: "AI 客服", manual: "手動" };

export default function AnalyticsPage() {
  const { bot } = useBot();
  const [days, setDays] = useState(30);
  const [data] = useLoad<Analytics>(`/bots/${bot.id}/analytics?days=${days}`);
  const [spots] = useLoad<{ nodes: Hotspot[] }>(`/bots/${bot.id}/analytics/hotspots?days=${days}`);
  const [service] = useLoad<ServiceReport>(`/bots/${bot.id}/analytics/service?days=${days}`);
  const maxDay = Math.max(1, ...(data?.daily.map((d) => Math.max(d.active, d.new)) ?? []));
  const maxSource = Math.max(1, ...(data?.sources.map((s) => s.count) ?? []));

  return (
    <div className="stack">
      <div className="row">
        <h1 className="grow" style={{ margin: 0 }}>數據報表</h1>
        <select style={{ width: "auto" }} value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="統計期間">
          <option value={7}>最近 7 天</option>
          <option value={30}>最近 30 天</option>
          <option value={90}>最近 90 天</option>
        </select>
      </div>

      <div className="grid-4">
        <Stat label="總用戶" value={data?.total} sub={data && `可觸及 ${data.reachable}`} />
        <Stat label="新用戶" value={data?.new} sub={`最近 ${days} 天`} />
        <Stat label="活躍用戶" value={data?.active} sub="期間內有傳訊息" />
        <Stat label="互動率" value={data ? pct(data.engagement_rate) : undefined} sub="活躍 ÷ 可觸及" />
        <Stat label="封鎖" value={data?.blocked} sub="LINE 期間內封鎖" />
      </div>

      <div className="grid-2">
        <div className="card stack">
          <h2>每日新用戶與活躍</h2>
          {data?.daily.length === 0 && <p className="muted small">這段期間沒有資料。</p>}
          {data?.daily.map((d) => (
            <div key={d.date} className="day-row small" style={{ gridTemplateColumns: "44px 1fr 90px" }}>
              <span className="muted">{d.date.slice(5)}</span>
              <div className="stack" style={{ gap: 2 }}>
                <div className="day-bar" style={{ width: `${(d.active / maxDay) * 100}%` }} title={`活躍 ${d.active}`}><span className="seg ok" style={{ flex: 1 }} /></div>
                <div className="day-bar" style={{ width: `${(d.new / maxDay) * 100}%`, height: 8 }} title={`新用戶 ${d.new}`}><span className="seg miss" style={{ flex: 1 }} /></div>
              </div>
              <span className="muted">活躍 {d.active}・新 {d.new}</span>
            </div>
          ))}
          {!!data?.daily.length && (
            <div className="row small muted"><span><span className="dot ok" /> 活躍用戶</span><span><span className="dot miss" /> 新用戶</span></div>
          )}
        </div>
        <div className="card stack">
          <h2>新用戶來源</h2>
          {data?.sources.map((s) => (
            <div key={s.name} className="day-row small" style={{ gridTemplateColumns: "minmax(70px, 140px) 1fr 36px" }}>
              <span className="muted" title={s.name} style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{s.name}</span>
              <div className="day-bar" style={{ width: `${(s.count / maxSource) * 100}%` }}><span className="seg ok" style={{ flex: 1 }} /></div>
              <span>{s.count}</span>
            </div>
          ))}
          {data?.sources.length === 0 && <p className="muted small">沒有新用戶。</p>}
          <p className="muted small">來源來自<Link to={`/bots/${bot.id}/links`}>導流工具</Link>（參數 source）。</p>
          <h2>渠道</h2>
          {data && Object.entries(data.by_channel).map(([k, n]) => (
            <div key={k} className="row small"><span className="grow">{CHANNEL_LABEL[k] ?? k}</span><b>{n}</b></div>
          ))}
        </div>
      </div>

      <div className="card stack">
        <h2>互動熱點</h2>
        <p className="muted small">有回覆按鈕的訊息：顯示次數、按鈕點擊率，以及看到後沒點任何按鈕就離開的人數（流程斷點）。</p>
        <div className="table-wrap">
          <table>
            <thead><tr><th>腳本／訊息</th><th>顯示</th><th>點擊率</th><th>斷點</th><th>各按鈕點擊</th></tr></thead>
            <tbody>
              {spots?.nodes.map((n) => (
                <tr key={`${n.flow_id}-${n.node_id}`}>
                  <td>
                    <Link to={`/bots/${bot.id}/flows/${n.flow_id}`}>{n.flow_name}</Link>
                    <div className="small muted clamp">{n.text}</div>
                  </td>
                  <td>{n.shown}</td>
                  <td><b>{pct(n.click_rate)}</b></td>
                  <td className={n.dropped / n.shown > 0.5 ? "error" : ""}>{n.dropped}（{pct(n.dropped / n.shown)}）</td>
                  <td>
                    <div className="stack" style={{ gap: 2 }}>
                      {n.buttons.map((b) => {
                        const max = Math.max(1, ...n.buttons.map((x) => x.clicks));
                        return (
                          <div key={b.label} className="day-row small" style={{ gridTemplateColumns: "minmax(60px, 120px) 1fr 30px" }}>
                            <span className="muted">{b.label}</span>
                            <div className="day-bar" style={{ width: `${(b.clicks / max) * 100}%` }}><span className="seg ok" style={{ flex: 1 }} /></div>
                            <span>{b.clicks}</span>
                          </div>
                        );
                      })}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {spots?.nodes.length === 0 && <p className="muted small">這段期間沒有顯示過回覆按鈕。</p>}
      </div>

      <div className="card stack">
        <div className="row"><h2 className="grow" style={{ margin: 0 }}>客服報表</h2><Link to={`/bots/${bot.id}/inbox`}>前往即時客服 →</Link></div>
        <div className="grid-4">
          <Stat label="轉真人次數" value={service?.handoffs} sub={service && Object.entries(service.by_source).map(([k, n]) => `${SOURCE_LABEL[k] ?? k} ${n}`).join("・")} />
          <Stat label="平均首次回覆" value={service?.avg_first_reply_min != null ? `${service.avg_first_reply_min} 分` : "—"} sub={service?.median_first_reply_min != null ? `中位數 ${service.median_first_reply_min} 分` : undefined} />
          <Stat label="未回覆" value={service?.unreplied} sub={service && `目前等待中 ${service.waiting_now}`} />
          <Stat label="客服訊息數" value={service?.agent_messages} sub={service && `已結案 ${service.closed}`} />
        </div>
      </div>

      <AgentTable days={days} />
    </div>
  );
}

function Stat({ label, value, sub }: { label: string; value?: number | string; sub?: string | false | null }) {
  return (
    <div className="card">
      <div className="muted small">{label}</div>
      <div className="stat">{value ?? "–"}</div>
      {sub && <div className="muted small">{sub}</div>}
    </div>
  );
}
