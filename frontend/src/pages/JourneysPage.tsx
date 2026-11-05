import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, Journey, JourneySummary } from "../api";
import { useBot } from "../App";
import { useLoad } from "../useLoad";
import { TEMPLATES } from "../journey/templates";

export default function JourneysPage() {
  const { bot } = useBot();
  const navigate = useNavigate();
  const [journeys] = useLoad<JourneySummary[]>(`/bots/${bot.id}/journeys`);
  const [error, setError] = useState("");

  const create = async (templateId: string) => {
    const t = TEMPLATES.find((x) => x.id === templateId)!;
    try {
      const j = await api<Journey>(`/bots/${bot.id}/journeys`, "POST", { name: t.id === "blank" ? "新旅程" : t.name, graph: t.graph });
      if (t.goal_tag) await api(`/journeys/${j.id}`, "PATCH", { goal_tag: t.goal_tag });
      navigate(`/bots/${bot.id}/journeys/${j.id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="stack">
      <h1>用戶旅程</h1>
      <div className="card stack">
        <h2>從模板建立</h2>
        <p className="muted small">旅程會在事件發生後自動執行，可以等待幾小時或幾天再推送，並依標籤、參數分流。建立後預設為停用，確認內容再啟用。</p>
        <div className="kind-grid">
          {TEMPLATES.map((t) => (
            <button key={t.id} type="button" className="kind-option" onClick={() => create(t.id)}>
              <b>{t.name}</b>
              <span className="muted small">{t.desc}</span>
            </button>
          ))}
        </div>
        {error && <p className="error">{error}</p>}
      </div>
      <div className="card">
        <div className="table-wrap">
          <table>
            <thead><tr><th>旅程</th><th>觸發</th><th>狀態</th><th>進入人數</th><th>進行中</th><th>轉換</th></tr></thead>
            <tbody>
              {journeys?.map((j) => (
                <tr key={j.id} className="clickable" onClick={() => navigate(`/bots/${bot.id}/journeys/${j.id}`)}>
                  <td><Link to={`/bots/${bot.id}/journeys/${j.id}`} onClick={(e) => e.stopPropagation()}>{j.name}</Link></td>
                  <td className="small">{j.trigger_label}</td>
                  <td>{j.active ? <span className="badge open">啟用中</span> : <span className="badge">停用</span>}</td>
                  <td>{j.runs}</td>
                  <td>{j.active_runs}</td>
                  <td>{j.goal_tag ? `${j.converted}（${j.runs ? Math.round((j.converted / j.runs) * 100) : 0}%）` : <span className="muted small">未設目標</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {journeys?.length === 0 && <p className="muted">還沒有旅程。從上面的模板開始吧。</p>}
      </div>
    </div>
  );
}
