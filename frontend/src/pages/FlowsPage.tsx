import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, Flow, FlowSummary } from "../api";
import { useBot } from "../App";
import { useLoad } from "../useLoad";

export default function FlowsPage() {
  const { bot } = useBot();
  const [flows] = useLoad<FlowSummary[]>(`/bots/${bot.id}/flows`);
  const [name, setName] = useState("");
  const navigate = useNavigate();

  const role = (id: number) =>
    id === bot.welcome_flow_id ? "歡迎腳本" : id === bot.fallback_flow_id ? "預設回覆" : "";

  return (
    <div className="stack">
      <h1>機器人腳本</h1>
      <form
        className="row"
        onSubmit={async (e) => {
          e.preventDefault();
          const flow = await api<Flow>(`/bots/${bot.id}/flows`, "POST", { name });
          navigate(`/bots/${bot.id}/flows/${flow.id}`);
        }}
      >
        <input className="grow" placeholder="新腳本名稱，例如「新品介紹」" value={name} onChange={(e) => setName(e.target.value)} required />
        <button className="btn primary">新增腳本</button>
      </form>
      <div className="card">
        <table>
          <thead>
            <tr>
              <th>名稱</th>
              <th>用途</th>
              <th>最後更新</th>
            </tr>
          </thead>
          <tbody>
            {flows?.map((f) => (
              <tr key={f.id} className="clickable" onClick={() => navigate(`/bots/${bot.id}/flows/${f.id}`)}>
                <td>
                  <Link to={`/bots/${bot.id}/flows/${f.id}`}>{f.name}</Link>
                </td>
                <td>{role(f.id) && <span className="badge open">{role(f.id)}</span>}</td>
                <td className="muted">{new Date(f.updated_at).toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {flows?.length === 0 && <p className="muted">還沒有腳本。</p>}
      </div>
    </div>
  );
}
