import { useEffect, useState } from "react";
import { api, ApiError, Broadcast, Condition, Tag } from "../api";
import { useBot } from "../App";
import { CHANNEL_LABEL } from "../components";
import { useLoad } from "../useLoad";
import {
  MISSED_HINT,
  NO_AUDIENCE_HINT,
  broadcastCount,
  broadcastNeedsAttention,
  broadcastNoAudienceText,
  broadcastRequestError,
  broadcastResult,
  broadcastStatusLabel,
  broadcastTime,
  broadcastErrorText,
  SCHEDULED_RESULT_PREFIX,
  broadcastScheduleError,
  cancelConfirmText,
  isNoAudienceError,
  localTime,
  SCHEDULE_EMPTY_TEXT,
  SCHEDULE_PAST_TEXT,
  scheduleConfirmText,
  scheduleIsPast,
  scheduleToIso,
} from "./broadcastStatus";

interface Preview {
  total: number;
  layers: number[];
  by_channel: Record<string, number>;
}

function describe(c: Condition): string {
  if (c.kind === "tag") return `${c.op === "not_has" ? "沒有" : "有"}標籤「${c.tag}」`;
  if (c.kind === "channel") return `渠道是 ${CHANNEL_LABEL[c.value || ""] ?? c.value}`;
  return `參數 ${c.key} ${c.op === "exists" ? "已填寫" : c.op === "contains" ? `包含 ${c.value}` : `= ${c.value}`}`;
}

export default function BroadcastPage() {
  const { bot } = useBot();
  const [tags] = useLoad<Tag[]>(`/bots/${bot.id}/tags`);
  const [history, reloadHistory, historyError] = useLoad<Broadcast[]>(`/bots/${bot.id}/broadcasts`);
  const [conditions, setConditions] = useState<Condition[]>([]);
  const [draft, setDraft] = useState<Condition>({ kind: "tag", op: "has", tag: "" });
  const [preview, setPreview] = useState<Preview | null>(null);
  const [name, setName] = useState("");
  const [text, setText] = useState("");
  const [imageUrl, setImageUrl] = useState("");
  const [status, setStatus] = useState("");
  const [statusAlert, setStatusAlert] = useState(false);
  const [sending, setSending] = useState(false);
  const [mode, setMode] = useState<"now" | "schedule">("now");
  const [scheduleAt, setScheduleAt] = useState("");
  const [cancelError, setCancelError] = useState("");
  const [cancelingId, setCancelingId] = useState<number | null>(null);

  async function cancelSchedule(b: Broadcast) {
    if (cancelingId !== null) return; // a second press while the first runs would meet a 409 for a cancel that worked
    if (!confirm(cancelConfirmText(b.name, b.scheduled_at))) return;
    setCancelError("");
    setCancelingId(b.id);
    try {
      await api<Broadcast>(`/broadcasts/${b.id}/cancel`, "POST");
      setStatus((s) => (s.startsWith(SCHEDULED_RESULT_PREFIX) ? "" : s)); // the form must not keep saying "scheduled" for a cancelled row
    } catch (err) {
      setCancelError(err instanceof Error ? err.message : String(err)); // e.g. 409: shown as the server wrote it
    } finally {
      setCancelingId(null);
      reloadHistory(); // success or not, the table must show what the server now has
    }
  }

  useEffect(() => {
    api<Preview>(`/bots/${bot.id}/audience/preview`, "POST", { conditions }).then(setPreview);
  }, [bot.id, conditions]);

  const draftValid =
    (draft.kind === "tag" && draft.tag) || (draft.kind === "channel" && draft.value) || (draft.kind === "param" && draft.key);
  const max = preview?.layers[0] || 1;

  return (
    <div className="stack">
      <h1>分眾推播</h1>
      <div className="grid-2">
        <div className="card stack">
          <h2>1. 篩選受眾</h2>
          <p className="muted small">條件會一層層疊加（全部都要符合）。</p>
          <div className="row">
            <select style={{ width: "auto" }} value={draft.kind} onChange={(e) => setDraft({ kind: e.target.value as Condition["kind"], op: e.target.value === "tag" ? "has" : "eq" })}>
              <option value="tag">標籤</option>
              <option value="channel">渠道</option>
              <option value="param">參數</option>
            </select>
            {draft.kind === "tag" && (
              <>
                <select style={{ width: "auto" }} value={draft.op} onChange={(e) => setDraft({ ...draft, op: e.target.value })}>
                  <option value="has">有</option>
                  <option value="not_has">沒有</option>
                </select>
                <select className="grow" value={draft.tag} onChange={(e) => setDraft({ ...draft, tag: e.target.value })}>
                  <option value="">選擇標籤</option>
                  {tags?.map((t) => <option key={t.id} value={t.name}>{t.name}</option>)}
                </select>
              </>
            )}
            {draft.kind === "channel" && (
              <select className="grow" value={draft.value || ""} onChange={(e) => setDraft({ ...draft, value: e.target.value })}>
                <option value="">選擇渠道</option>
                <option value="line">LINE</option>
                <option value="webchat">WebChat</option>
                <option value="messenger">Messenger</option>
                <option value="instagram">Instagram</option>
              </select>
            )}
            {draft.kind === "param" && (
              <>
                <input style={{ width: 110 }} placeholder="參數" value={draft.key || ""} onChange={(e) => setDraft({ ...draft, key: e.target.value })} />
                <select style={{ width: "auto" }} value={draft.op} onChange={(e) => setDraft({ ...draft, op: e.target.value })}>
                  <option value="eq">等於</option>
                  <option value="contains">包含</option>
                  <option value="exists">已填寫</option>
                </select>
                {draft.op !== "exists" && <input className="grow" placeholder="值" value={draft.value || ""} onChange={(e) => setDraft({ ...draft, value: e.target.value })} />}
              </>
            )}
            <button className="btn" disabled={!draftValid} onClick={() => setConditions([...conditions, draft])}>
              ＋ 而且
            </button>
          </div>
          {preview && (
            <div className="funnel" aria-label="受眾人數">
              <div className="row small"><span className="grow">全部用戶</span><span>{preview.layers[0]}</span></div>
              <div className="funnel-bar" style={{ width: "100%" }} />
              {conditions.map((c, i) => (
                <div key={i} className="stack" style={{ gap: 2 }}>
                  <div className="row small">
                    <span className="grow">{describe(c)}</span>
                    <span>{preview.layers[i + 1]}</span>
                    <button className="btn small" onClick={() => setConditions(conditions.filter((_, j) => j !== i))}>移除</button>
                  </div>
                  <div className="funnel-bar" style={{ width: `${Math.max(((preview.layers[i + 1] ?? 0) / max) * 100, 4)}%` }} />
                </div>
              ))}
              <p>
                符合 <strong>{preview.total}</strong> 人
                {Object.entries(preview.by_channel).map(([ch, n]) => ` · ${CHANNEL_LABEL[ch] ?? ch} ${n}`)}
              </p>
            </div>
          )}
        </div>
        <form
          className="card stack"
          onSubmit={async (e) => {
            e.preventDefault();
            if (sending) return; // a second press while the first is running would send the same broadcast twice
            let scheduledIso: string | null = null;
            if (mode === "schedule") {
              scheduledIso = scheduleToIso(scheduleAt);
              if (scheduledIso === null || scheduleIsPast(scheduleAt)) {
                setStatus(scheduledIso === null ? SCHEDULE_EMPTY_TEXT : SCHEDULE_PAST_TEXT);
                setStatusAlert(true);
                return;
              }
              if (!confirm(scheduleConfirmText(localTime(scheduledIso), preview?.total ?? 0))) return;
            } else if (!confirm(`確定推播給 ${preview?.total ?? 0} 人？送出後無法收回。`)) return;
            setStatus(mode === "schedule" ? "排程中…" : "推播中…");
            setStatusAlert(false);
            setSending(true);
            try {
              const bc = await api<Broadcast>(`/bots/${bot.id}/broadcasts`, "POST", {
                name, conditions, text, image_url: imageUrl, ...(scheduledIso ? { scheduled_at: scheduledIso } : {}),
              });
              const result = broadcastResult(bc);
              setStatus(result.text);
              setStatusAlert(result.alert);
              reloadHistory();
            } catch (err) {
              const message = err instanceof Error ? err.message : String(err);
              if (isNoAudienceError(message)) {
                setStatus(broadcastNoAudienceText(message)); // refused before anything was written or sent
                setStatusAlert(true);
                api<Preview>(`/bots/${bot.id}/audience/preview`, "POST", { conditions }).then(setPreview);
                return;
              }
              // The server refused it (4xx) = nothing was created. A 5xx or no answer at all can come after the row was written.
              const definite = err instanceof ApiError && err.status >= 400 && err.status < 500;
              setStatus(mode === "schedule" ? broadcastScheduleError(message, definite) : broadcastRequestError(message));
              setStatusAlert(true);
              reloadHistory(); // the broadcast may exist anyway; a failing reload keeps the message above and the old table
            } finally {
              setSending(false);
            }
          }}
        >
          <h2>2. 訊息內容</h2>
          <div className="row" role="radiogroup" aria-label="送出時間">
            <label className="row"><input type="radio" name="send-mode" checked={mode === "now"} onChange={() => setMode("now")} style={{ width: "auto" }} />立即推播</label>
            <label className="row"><input type="radio" name="send-mode" checked={mode === "schedule"} onChange={() => setMode("schedule")} style={{ width: "auto" }} />排程推播</label>
          </div>
          {mode === "schedule" && (
            <label className="field"><span>排程時間（你的本地時間）</span><input type="datetime-local" value={scheduleAt} onChange={(e) => setScheduleAt(e.target.value)} /></label>
          )}
          <label className="field"><span>推播名稱（內部用）</span><input value={name} onChange={(e) => setName(e.target.value)} required /></label>
          <label className="field"><span>文字</span><textarea value={text} onChange={(e) => setText(e.target.value)} required /></label>
          <label className="field"><span>圖片網址（選填）</span><input value={imageUrl} onChange={(e) => setImageUrl(e.target.value)} /></label>
          <p className="muted small">LINE 推播會使用官方帳號的訊息額度；分得越細，用量越少。</p>
          <button className="btn primary" disabled={!preview?.total || sending}>{mode === "schedule" ? "排程推播" : "立即推播"}</button>
          {preview?.total === 0 && <p className="error small">{NO_AUDIENCE_HINT}</p>}
          {status && <p className={statusAlert ? "error" : undefined} style={{ whiteSpace: "pre-line" }}>{status}</p>}
        </form>
      </div>
      <div className="card">
        <h2>推播紀錄</h2>
        <p className="muted small">{MISSED_HINT}</p>
        {historyError && <p className="error small">推播紀錄讀取失敗：{historyError}（表格可能不是最新）</p>}
        {cancelError && <p className="error small" style={{ whiteSpace: "pre-line" }}>取消排程失敗：{cancelError}</p>}
        <table>
          <thead><tr><th>名稱</th><th>條件</th><th>人數</th><th>狀態</th><th>時間</th><th>說明</th><th>操作</th></tr></thead>
          <tbody>
            {history?.map((b) => (
              <tr key={b.id}>
                <td>{b.name}</td>
                <td className="small">{b.conditions.map(describe).join(" 且 ") || "全部"}</td>
                <td>{broadcastCount(b)}</td>
                <td>{broadcastNeedsAttention(b.status) ? <span className="error">{broadcastStatusLabel(b.status)}</span> : broadcastStatusLabel(b.status)}</td>
                <td className="muted">{broadcastTime(b) && new Date(broadcastTime(b)).toLocaleString()}</td>
                <td className="small muted" style={{ whiteSpace: "pre-line" }}>{broadcastErrorText(b)}</td>
                <td>{b.status === "scheduled" && <button className="btn small" disabled={cancelingId !== null} onClick={() => cancelSchedule(b)}>取消排程</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {history?.length === 0 && <p className="muted">尚無推播。</p>}
      </div>
    </div>
  );
}
