import { CampaignSummary, Condition, FlowSummary, Tag, TrackLink } from "../api";
import { useBot } from "../App";
import { useLoad } from "../useLoad";
import { describeCondition, JourneyData, TRIGGER_LABEL } from "./journeyTypes";

interface Props {
  kind: string;
  data: JourneyData;
  onChange: (data: JourneyData) => void;
}

const splitList = (s: string) => s.split(/[,，]/).map((x) => x.trim()).filter(Boolean);

function toLocalInput(iso?: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

export default function JourneyNodeForm({ kind, data, onChange }: Props) {
  const { bot } = useBot();
  const set = (patch: Partial<JourneyData>) => onChange({ ...data, ...patch });
  const [tags] = useLoad<Tag[]>(`/bots/${bot.id}/tags`);
  const [campaigns] = useLoad<CampaignSummary[]>(kind === "trigger" ? `/bots/${bot.id}/campaigns` : null);
  const [links] = useLoad<TrackLink[]>(kind === "trigger" ? `/bots/${bot.id}/links` : null);
  const [flows] = useLoad<FlowSummary[]>(kind === "send" ? `/bots/${bot.id}/flows` : null);

  switch (kind) {
    case "trigger":
      return (
        <div className="stack">
          <label className="field">
            <span>什麼時候開始這段旅程</span>
            <select value={data.event || "follow"} onChange={(e) => onChange({ event: e.target.value })}>
              {Object.entries(TRIGGER_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          </label>
          {data.event === "tag_added" && (
            <label className="field">
              <span>哪個標籤（留空＝任何標籤）</span>
              <input list="journey-tags" value={data.tag || ""} onChange={(e) => set({ tag: e.target.value })} />
              <datalist id="journey-tags">{tags?.map((t) => <option key={t.id} value={t.name} />)}</datalist>
            </label>
          )}
          {data.event === "campaign" && (
            <label className="field">
              <span>哪個活動（留空＝任何活動）</span>
              <select value={data.campaign_id ?? ""} onChange={(e) => set({ campaign_id: Number(e.target.value) || undefined })}>
                <option value="">任何活動</option>
                {campaigns?.map((c) => <option key={c.id} value={c.id}>{c.kind_label}：{c.name}</option>)}
              </select>
            </label>
          )}
          {data.event === "link_join" && (
            <label className="field">
              <span>哪個導流連結（留空＝任何連結）</span>
              <select value={data.link_id ?? ""} onChange={(e) => set({ link_id: Number(e.target.value) || undefined })}>
                <option value="">任何連結</option>
                {links?.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
              </select>
            </label>
          )}
          {data.event === "manual" && <p className="muted small">啟用旅程後，在上方按「依受眾加入」挑選要進入旅程的用戶。</p>}
          <p className="muted small">同一位用戶預設只會進入一次；可在上方勾選「允許重複進入」。</p>
        </div>
      );

    case "condition":
      return <ConditionList rules={data.rules || []} tags={tags || []} onChange={(rules) => set({ rules })} />;

    case "wait":
      return (
        <div className="stack">
          <label className="field">
            <span>等待方式</span>
            <select value={data.mode || "duration"} onChange={(e) => set({ mode: e.target.value as JourneyData["mode"] })}>
              <option value="duration">等一段時間</option>
              <option value="time_of_day">等到下一個指定時刻（例如早上 9 點）</option>
              <option value="until">等到指定日期時間</option>
            </select>
          </label>
          {(data.mode || "duration") === "duration" && (
            <div className="row">
              <input type="number" min={0} style={{ width: 90 }} value={data.amount ?? 1} onChange={(e) => set({ amount: Number(e.target.value) })} aria-label="時間長度" />
              <select style={{ width: "auto" }} value={data.unit || "hours"} onChange={(e) => set({ unit: e.target.value as JourneyData["unit"] })} aria-label="單位">
                <option value="minutes">分鐘</option>
                <option value="hours">小時</option>
                <option value="days">天</option>
              </select>
            </div>
          )}
          {data.mode === "time_of_day" && <input type="time" value={data.time || "09:00"} onChange={(e) => set({ time: e.target.value })} aria-label="時刻" />}
          {data.mode === "until" && (
            <input type="datetime-local" value={toLocalInput(data.until)} onChange={(e) => set({ until: e.target.value ? new Date(e.target.value).toISOString() : undefined })} aria-label="日期時間" />
          )}
          <p className="muted small">排程器每 15 秒檢查一次，時間到了就往下走。指定時刻以台灣時間計算。</p>
        </div>
      );

    case "send": {
      const buttons = data.buttons || [];
      const useFlow = data.flow_id !== undefined;
      return (
        <div className="stack">
          <div className="row">
            <label className="row"><input type="radio" checked={!useFlow} onChange={() => onChange({ text: data.text || "", buttons })} /> 傳訊息</label>
            <label className="row"><input type="radio" checked={useFlow} onChange={() => onChange({ flow_id: flows?.[0]?.id ?? 0 })} /> 執行腳本</label>
          </div>
          {useFlow ? (
            <label className="field">
              <span>腳本（可用腳本裡的回覆按鈕、問卷、活動）</span>
              <select value={data.flow_id || ""} onChange={(e) => set({ flow_id: Number(e.target.value) })}>
                {flows?.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
              </select>
            </label>
          ) : (
            <>
              <label className="field">
                <span>訊息文字（可用 {"{{name}}"}、{"{{param.欄位}}"}）</span>
                <textarea value={data.text || ""} onChange={(e) => set({ text: e.target.value })} />
              </label>
              <label className="field">
                <span>圖片網址（選填）</span>
                <input value={data.image_url || ""} onChange={(e) => set({ image_url: e.target.value })} />
              </label>
              <h3>連結按鈕（會記錄點擊）</h3>
              {buttons.map((b, i) => (
                <div key={i} className="list-item">
                  <div className="row">
                    <input className="grow" placeholder="按鈕文字" value={b.label} onChange={(e) => set({ buttons: buttons.map((x, j) => (j === i ? { ...x, label: e.target.value } : x)) })} aria-label="按鈕文字" />
                    <button type="button" className="btn small danger" onClick={() => set({ buttons: buttons.filter((_, j) => j !== i) })}>刪除</button>
                  </div>
                  <input placeholder="https://" value={b.url} onChange={(e) => set({ buttons: buttons.map((x, j) => (j === i ? { ...x, url: e.target.value } : x)) })} aria-label="按鈕連結" />
                </div>
              ))}
              <button type="button" className="btn" onClick={() => set({ buttons: [...buttons, { label: "看看", url: "" }] })}>＋ 連結按鈕</button>
            </>
          )}
          <p className="muted small">LINE 用 push 傳送，會用到官方帳號的訊息額度。已封鎖的用戶不會傳送。</p>
        </div>
      );
    }

    case "split": {
      const branches = data.branches || [];
      const total = branches.reduce((s, b) => s + (b.weight > 0 ? b.weight : 0), 0) || 1;
      return (
        <div className="stack">
          <p className="muted small">依比例隨機分組。沒有接下一步的分支是「控制組」：不收任何訊息，用來比較轉換率。</p>
          {branches.map((b, i) => (
            <div key={i} className="row">
              <input className="grow" value={b.label} placeholder={`分支 ${i + 1}`} onChange={(e) => set({ branches: branches.map((x, j) => (j === i ? { ...x, label: e.target.value } : x)) })} aria-label="分支名稱" />
              <input type="number" min={0} style={{ width: 70 }} value={b.weight} onChange={(e) => set({ branches: branches.map((x, j) => (j === i ? { ...x, weight: Number(e.target.value) } : x)) })} aria-label="比例" />
              <span className="muted small" style={{ width: 44 }}>{Math.round((Math.max(b.weight, 0) / total) * 100)}%</span>
              <button type="button" className="btn small danger" disabled={branches.length <= 2} onClick={() => set({ branches: branches.filter((_, j) => j !== i) })} aria-label="刪除分支">×</button>
            </div>
          ))}
          <button type="button" className="btn" onClick={() => set({ branches: [...branches, { label: branches.length === 2 ? "控制組" : `分支 ${branches.length + 1}`, weight: 10 }] })}>＋ 分支</button>
        </div>
      );
    }

    case "tag":
      return (
        <div className="stack">
          <label className="field"><span>貼上標籤（逗號分隔）</span><input value={(data.add || []).join(",")} onChange={(e) => set({ add: splitList(e.target.value) })} /></label>
          <label className="field"><span>移除標籤（逗號分隔）</span><input value={(data.remove || []).join(",")} onChange={(e) => set({ remove: splitList(e.target.value) })} /></label>
        </div>
      );

    default:
      return null;
  }
}

export function ConditionList({ rules, tags, onChange }: { rules: Condition[]; tags: Tag[]; onChange: (rules: Condition[]) => void }) {
  const update = (i: number, patch: Partial<Condition>) => onChange(rules.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  return (
    <div className="stack">
      <p className="muted small">全部條件都符合走「符合」，否則走「不符合」（沒接就離開旅程）。</p>
      {rules.map((r, i) => (
        <div key={i} className="list-item">
          <div className="row">
            <select style={{ width: "auto" }} value={r.kind} onChange={(e) => update(i, { kind: e.target.value as Condition["kind"], op: e.target.value === "tag" ? "has" : "eq", tag: "", key: "", value: "" })} aria-label="條件類型">
              <option value="tag">標籤</option>
              <option value="channel">渠道</option>
              <option value="param">參數</option>
            </select>
            <span className="grow small muted">{describeCondition(r)}</span>
            <button type="button" className="btn small danger" onClick={() => onChange(rules.filter((_, j) => j !== i))} aria-label="刪除條件">×</button>
          </div>
          {r.kind === "tag" && (
            <div className="row">
              <select style={{ width: "auto" }} value={r.op} onChange={(e) => update(i, { op: e.target.value })} aria-label="有或沒有">
                <option value="has">有</option>
                <option value="not_has">沒有</option>
              </select>
              <input className="grow" list="condition-tags" value={r.tag || ""} placeholder="標籤" onChange={(e) => update(i, { tag: e.target.value })} aria-label="標籤" />
              <datalist id="condition-tags">{tags.map((t) => <option key={t.id} value={t.name} />)}</datalist>
            </div>
          )}
          {r.kind === "channel" && (
            <select value={r.value || ""} onChange={(e) => update(i, { value: e.target.value })} aria-label="渠道">
              <option value="">選擇渠道</option>
              <option value="line">LINE</option>
              <option value="webchat">WebChat</option>
              <option value="messenger">Messenger</option>
              <option value="instagram">Instagram</option>
            </select>
          )}
          {r.kind === "param" && (
            <div className="row">
              <input style={{ width: 100 }} placeholder="參數" value={r.key || ""} onChange={(e) => update(i, { key: e.target.value })} aria-label="參數名稱" />
              <select style={{ width: "auto" }} value={r.op} onChange={(e) => update(i, { op: e.target.value })} aria-label="比較方式">
                <option value="eq">等於</option>
                <option value="contains">包含</option>
                <option value="exists">已填寫</option>
              </select>
              {r.op !== "exists" && <input className="grow" placeholder="值" value={r.value || ""} onChange={(e) => update(i, { value: e.target.value })} aria-label="值" />}
            </div>
          )}
        </div>
      ))}
      <button type="button" className="btn" onClick={() => onChange([...rules, { kind: "tag", op: "has", tag: "" }])}>＋ 條件</button>
    </div>
  );
}
