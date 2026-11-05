import { useState } from "react";
import { api, FlowSummary, Trigger } from "../api";
import { useBot } from "../App";
import { useLoad } from "../useLoad";

export default function TriggersPage() {
  const { bot } = useBot();
  const [triggers, reload] = useLoad<Trigger[]>(`/bots/${bot.id}/triggers`);
  const [flows] = useLoad<FlowSummary[]>(`/bots/${bot.id}/flows`);
  const [keywords, setKeywords] = useState("");
  const [match, setMatch] = useState<"exact" | "contains">("contains");
  const [flowId, setFlowId] = useState("");
  const [error, setError] = useState("");

  const flowName = (id: number) => flows?.find((f) => f.id === id)?.name ?? `#${id}`;

  return (
    <div className="stack">
      <h1>關鍵字回覆</h1>
      <p className="muted">用戶傳來的文字符合關鍵字時，執行對應腳本。完全符合優先於包含。都沒有符合時，執行「預設回覆」腳本。</p>
      <form
        className="card stack"
        onSubmit={async (e) => {
          e.preventDefault();
          try {
            await api(`/bots/${bot.id}/triggers`, "POST", {
              keywords: keywords.split(/[,，\n]/),
              match,
              flow_id: Number(flowId),
            });
            setKeywords("");
            setError("");
            reload();
          } catch (err) {
            setError(err instanceof Error ? err.message : String(err));
          }
        }}
      >
        <label className="field">
          <span>關鍵字（逗號分隔）</span>
          <input value={keywords} onChange={(e) => setKeywords(e.target.value)} placeholder="營業時間, 幾點開" required />
        </label>
        <div className="row">
          <select style={{ width: "auto" }} value={match} onChange={(e) => setMatch(e.target.value as "exact" | "contains")}>
            <option value="contains">訊息包含關鍵字</option>
            <option value="exact">訊息完全等於關鍵字</option>
          </select>
          <span>→ 執行</span>
          <select className="grow" value={flowId} onChange={(e) => setFlowId(e.target.value)} required>
            <option value="">選擇腳本</option>
            {flows?.map((f) => (
              <option key={f.id} value={f.id}>
                {f.name}
              </option>
            ))}
          </select>
          <button className="btn primary">新增</button>
        </div>
        {error && <p className="error">{error}</p>}
      </form>
      <div className="card">
        <table>
          <thead>
            <tr>
              <th>關鍵字</th>
              <th>比對</th>
              <th>腳本</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {triggers?.map((t) => (
              <tr key={t.id}>
                <td>{t.keywords.join("、")}</td>
                <td>{t.match === "exact" ? "完全符合" : "包含"}</td>
                <td>{flowName(t.flow_id)}</td>
                <td>
                  <button
                    className="btn small danger"
                    onClick={async () => {
                      await api(`/triggers/${t.id}`, "DELETE");
                      reload();
                    }}
                  >
                    刪除
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {triggers?.length === 0 && <p className="muted">尚未設定關鍵字。</p>}
      </div>
    </div>
  );
}
