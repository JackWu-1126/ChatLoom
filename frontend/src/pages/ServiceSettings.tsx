import { useEffect, useState } from "react";
import { AgentReport, api, AssignConfig, Availability, TeamMember } from "../api";
import { useBot } from "../App";
import { useLoad } from "../useLoad";

const MODE_LABEL: Record<AssignConfig["mode"], string> = {
  manual: "手動指派（客服自己接手或互相轉派）",
  round_robin: "輪流指派",
  least_busy: "指派給手上對話最少的客服",
};

/** Settings card: how chats that need a human are assigned on this bot. */
export function AssignCard() {
  const { bot } = useBot();
  const [cfg, reload] = useLoad<AssignConfig>(`/bots/${bot.id}/assign-config`);
  const [team] = useLoad<TeamMember[]>(`/bots/${bot.id}/team`);
  const [status, setStatus] = useState("");
  if (!cfg) return null;

  const patch = async (body: Partial<AssignConfig>) => {
    try {
      await api(`/bots/${bot.id}/assign-config`, "PATCH", body);
      setStatus("已儲存");
      reload();
    } catch (e) {
      setStatus(e instanceof Error ? e.message : String(e));
    }
  };
  const agents = team?.filter((t) => t.role === "agent") ?? [];

  return (
    <div className="card stack">
      <h2>客服指派</h2>
      <label className="field">
        <span>對話轉真人時</span>
        <select value={cfg.mode} onChange={(e) => patch({ mode: e.target.value as AssignConfig["mode"] })}>
          {Object.entries(MODE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </label>
      {cfg.mode !== "manual" && (
        <>
          <label className="row"><input type="checkbox" checked={cfg.only_on_duty} onChange={(e) => patch({ only_on_duty: e.target.checked })} />只指派給上線中、且在值班時段內的客服</label>
          <label className="field">
            <span>每位客服同時最多處理幾個對話（0＝不限）</span>
            <input type="number" min={0} value={cfg.max_open} onChange={(e) => patch({ max_open: Number(e.target.value) })} />
          </label>
        </>
      )}
      <div className="stack" style={{ gap: 4 }}>
        <span className="muted small">可自動指派的客服（角色為客服、且被指派到這個機器人）：</span>
        {agents.length === 0 && <span className="small error">沒有客服帳號，請到「帳號管理」新增並勾選這個機器人。</span>}
        {agents.map((a) => (
          <div key={a.id} className="row small">
            <span className={`dot ${a.on_duty ? "ok" : "off"}`} />
            <span className="grow">{a.name}</span>
            <span className="muted">{a.on_duty ? "上線中" : a.available ? "非值班時段" : "離開"}・處理中 {a.open}</span>
          </div>
        ))}
      </div>
      {status && <p className="muted small">{status}</p>}
    </div>
  );
}

const WEEKDAYS = ["一", "二", "三", "四", "五", "六", "日"];

/** Account page card: the signed-in user's shift hours. */
export function ShiftCard() {
  const [state, setState] = useState<Availability | null>(null);
  const [days, setDays] = useState<number[]>([0, 1, 2, 3, 4]);
  const [start, setStart] = useState("09:00");
  const [end, setEnd] = useState("18:00");
  const [status, setStatus] = useState("");

  useEffect(() => {
    api<Availability>("/me/availability").then((a) => {
      setState(a);
      if (a.schedule) {
        setDays(a.schedule.days);
        setStart(a.schedule.start);
        setEnd(a.schedule.end);
      }
    });
  }, []);
  if (!state) return null;

  const save = async (body: Record<string, unknown>, done: string) => {
    try {
      setState(await api<Availability>("/me/availability", "PATCH", body));
      setStatus(done);
    } catch (e) {
      setStatus(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="card stack" style={{ maxWidth: 520 }}>
      <h2>值班時段</h2>
      <p className="muted small">設定後，只有在時段內（且側欄為「上線中」）才會被自動指派對話。台灣時間；跨夜班可設成 22:00–06:00。</p>
      <div className="row">
        {WEEKDAYS.map((d, i) => (
          <label key={i} className="row small">
            <input type="checkbox" checked={days.includes(i)} onChange={(e) => setDays(e.target.checked ? [...days, i] : days.filter((x) => x !== i))} />
            週{d}
          </label>
        ))}
      </div>
      <div className="row">
        <input type="time" style={{ width: "auto" }} value={start} onChange={(e) => setStart(e.target.value)} aria-label="開始時間" />
        <span>到</span>
        <input type="time" style={{ width: "auto" }} value={end} onChange={(e) => setEnd(e.target.value)} aria-label="結束時間" />
      </div>
      <div className="row">
        <button className="btn primary" onClick={() => save({ schedule: { days, start, end } }, "值班時段已儲存")}>儲存時段</button>
        {state.schedule && <button className="btn" onClick={() => save({ clear_schedule: true }, "已改為不限時段")}>不限時段</button>}
        <span className="muted small">目前：{state.schedule ? `週${state.schedule.days.map((d) => WEEKDAYS[d]).join("、")} ${state.schedule.start}–${state.schedule.end}` : "不限時段"}</span>
      </div>
      {status && <p className="muted small" role="status">{status}</p>}
    </div>
  );
}

/** Analytics section: per-agent performance. */
export function AgentTable({ days }: { days: number }) {
  const { bot } = useBot();
  const [report] = useLoad<AgentReport>(`/bots/${bot.id}/analytics/agents?days=${days}`);
  return (
    <div className="card stack">
      <div className="row">
        <h2 className="grow" style={{ margin: 0 }}>客服績效</h2>
        {report && <span className="muted small">目前未指派的對話：{report.unassigned_now}</span>}
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr><th>成員</th><th>被指派</th><th>已結案</th><th>處理中</th><th>回覆過的對話</th><th>訊息數</th><th>首次回覆（平均）</th></tr>
          </thead>
          <tbody>
            {report?.agents.map((a) => (
              <tr key={a.user_id}>
                <td><span className={`dot ${a.on_duty ? "ok" : "off"}`} /> {a.name}<span className="muted small">　{a.role_label}</span></td>
                <td>{a.assigned}</td>
                <td>{a.closed}</td>
                <td>{a.open_now}</td>
                <td>{a.chats}</td>
                <td>{a.messages}</td>
                <td>{a.avg_first_reply_min != null ? `${a.avg_first_reply_min} 分（${a.first_replies} 次）` : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {report?.agents.length === 0 && <p className="muted small">這段期間沒有客服紀錄。</p>}
    </div>
  );
}
