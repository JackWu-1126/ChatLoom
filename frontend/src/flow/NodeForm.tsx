import { CampaignSummary, FlowSummary } from "../api";
import { useBot } from "../App";
import { useLoad } from "../useLoad";
import { ButtonDef, NodeData, RuleDef } from "./nodeTypes";

interface Props {
  kind: string;
  data: NodeData;
  flows: FlowSummary[];
  currentFlowId: number;
  onChange: (data: NodeData) => void;
}

const splitList = (s: string) => s.split(/[,，]/);
const joinList = (a?: string[]) => (a || []).join(",");

export default function NodeForm({ kind, data, flows, currentFlowId, onChange }: Props) {
  const set = (patch: Partial<NodeData>) => onChange({ ...data, ...patch });

  switch (kind) {
    case "start":
      return <p className="muted">腳本從這裡開始。把右側的點拖到下一個節點。</p>;

    case "message": {
      const buttons = data.buttons || [];
      const setButton = (i: number, patch: Partial<ButtonDef>) =>
        set({ buttons: buttons.map((b, j) => (j === i ? { ...b, ...patch } : b)) });
      return (
        <div className="stack">
          <label className="field">
            <span>訊息文字（可用 {"{{name}}"}、{"{{param.欄位}}"}）</span>
            <textarea value={data.text || ""} onChange={(e) => set({ text: e.target.value })} />
          </label>
          <label className="field">
            <span>圖片網址（選填，需 https）</span>
            <input value={data.image_url || ""} onChange={(e) => set({ image_url: e.target.value })} />
          </label>
          <h3>按鈕</h3>
          <p className="muted small">有回覆按鈕時，腳本會停在這裡等用戶點擊；每個按鈕各自接到下一步。LINE 會顯示為快速回覆（最多 13 個、20 字）。</p>
          {buttons.map((b, i) => (
            <div key={i} className="list-item">
              <div className="row">
                <input className="grow" placeholder="按鈕文字" value={b.label} onChange={(e) => setButton(i, { label: e.target.value })} />
                <button type="button" className="btn small danger" onClick={() => set({ buttons: buttons.filter((_, j) => j !== i) })}>
                  刪除
                </button>
              </div>
              <input placeholder="連結網址（填了就變成外部連結按鈕）" value={b.url || ""} onChange={(e) => setButton(i, { url: e.target.value })} />
              {!b.url && (
                <input
                  placeholder="點擊時貼上標籤（逗號分隔）"
                  value={joinList(b.add_tags)}
                  onChange={(e) => setButton(i, { add_tags: splitList(e.target.value) })}
                />
              )}
            </div>
          ))}
          <button type="button" className="btn" onClick={() => set({ buttons: [...buttons, { label: `選項 ${buttons.length + 1}` }] })}>
            ＋ 新增按鈕
          </button>
        </div>
      );
    }

    case "input":
      return (
        <div className="stack">
          <label className="field">
            <span>提問內容</span>
            <textarea value={data.prompt || ""} onChange={(e) => set({ prompt: e.target.value })} />
          </label>
          <label className="field">
            <span>回答存到參數</span>
            <input value={data.param || ""} onChange={(e) => set({ param: e.target.value })} />
          </label>
          <label className="field">
            <span>格式檢查</span>
            <select value={data.validate || "any"} onChange={(e) => set({ validate: e.target.value })}>
              <option value="any">不檢查</option>
              <option value="number">數字</option>
              <option value="email">Email</option>
              <option value="phone">電話</option>
            </select>
          </label>
          {data.validate && data.validate !== "any" && (
            <label className="field">
              <span>格式錯誤時回覆</span>
              <input value={data.error_text || ""} placeholder="格式不正確，請再輸入一次。" onChange={(e) => set({ error_text: e.target.value })} />
            </label>
          )}
        </div>
      );

    case "tag":
      return (
        <div className="stack">
          <label className="field">
            <span>貼上標籤（逗號分隔）</span>
            <input value={joinList(data.add)} onChange={(e) => set({ add: splitList(e.target.value) })} />
          </label>
          <label className="field">
            <span>移除標籤（逗號分隔）</span>
            <input value={joinList(data.remove)} onChange={(e) => set({ remove: splitList(e.target.value) })} />
          </label>
        </div>
      );

    case "set_param":
      return (
        <div className="stack">
          <label className="field">
            <span>參數名稱</span>
            <input value={data.key || ""} onChange={(e) => set({ key: e.target.value })} />
          </label>
          <label className="field">
            <span>值（可用 {"{{name}}"}）</span>
            <input value={data.value || ""} onChange={(e) => set({ value: e.target.value })} />
          </label>
        </div>
      );

    case "condition": {
      const rules = data.rules || [];
      const setRule = (i: number, patch: Partial<RuleDef>) => set({ rules: rules.map((r, j) => (j === i ? { ...r, ...patch } : r)) });
      return (
        <div className="stack">
          <p className="muted small">由上而下比對，第一個符合的條件走對應出口；都不符合走「其他」。</p>
          {rules.map((r, i) => (
            <div key={i} className="list-item">
              <div className="row">
                <select
                  value={r.kind}
                  onChange={(e) =>
                    setRule(i, e.target.value === "tag" ? { kind: "tag", op: "has" } : { kind: "param", op: "eq" })
                  }
                >
                  <option value="tag">標籤</option>
                  <option value="param">參數</option>
                </select>
                <button type="button" className="btn small danger" onClick={() => set({ rules: rules.filter((_, j) => j !== i) })}>
                  刪除
                </button>
              </div>
              {r.kind === "tag" ? (
                <div className="row">
                  <select value={r.op} onChange={(e) => setRule(i, { op: e.target.value })}>
                    <option value="has">有</option>
                    <option value="not_has">沒有</option>
                  </select>
                  <input className="grow" placeholder="標籤名稱" value={r.tag || ""} onChange={(e) => setRule(i, { tag: e.target.value })} />
                </div>
              ) : (
                <>
                  <input placeholder="參數名稱" value={r.key || ""} onChange={(e) => setRule(i, { key: e.target.value })} />
                  <div className="row">
                    <select value={r.op} onChange={(e) => setRule(i, { op: e.target.value })}>
                      <option value="eq">等於</option>
                      <option value="neq">不等於</option>
                      <option value="contains">包含</option>
                      <option value="exists">已填寫</option>
                      <option value="not_exists">未填寫</option>
                    </select>
                    {!["exists", "not_exists"].includes(r.op) && (
                      <input className="grow" placeholder="值" value={r.value || ""} onChange={(e) => setRule(i, { value: e.target.value })} />
                    )}
                  </div>
                </>
              )}
            </div>
          ))}
          <button type="button" className="btn" onClick={() => set({ rules: [...rules, { kind: "tag", tag: "", op: "has" }] })}>
            ＋ 新增條件
          </button>
        </div>
      );
    }

    case "random": {
      const branches = data.branches || [];
      return (
        <div className="stack">
          <p className="muted small">依權重隨機選一條分支，例如抽籤、隨機文案。</p>
          {branches.map((b, i) => (
            <div key={i} className="row">
              <span>分支 {i + 1} 權重</span>
              <input
                type="number"
                min={0}
                style={{ width: 90 }}
                value={b.weight}
                onChange={(e) => set({ branches: branches.map((x, j) => (j === i ? { weight: Number(e.target.value) } : x)) })}
              />
              <button type="button" className="btn small danger" onClick={() => set({ branches: branches.filter((_, j) => j !== i) })}>
                刪除
              </button>
            </div>
          ))}
          <button type="button" className="btn" onClick={() => set({ branches: [...branches, { weight: 1 }] })}>
            ＋ 新增分支
          </button>
        </div>
      );
    }

    case "handoff":
      return (
        <div className="stack">
          <label className="field">
            <span>轉接時回覆</span>
            <textarea value={data.text || ""} onChange={(e) => set({ text: e.target.value })} />
          </label>
          <p className="muted small">對話會出現在「即時客服」的等待中，機器人暫停回覆，直到客服交回機器人。</p>
        </div>
      );

    case "campaign":
      return <CampaignNodeForm data={data} set={set} />;

    case "ai":
      return (
        <div className="stack">
          <label className="field">
            <span>進入時先說（選填）</span>
            <textarea value={data.text || ""} onChange={(e) => set({ text: e.target.value })} />
          </label>
          <label className="field">
            <span>給 AI 的額外指示（選填，例如「只回答退換貨相關問題」）</span>
            <textarea value={data.instructions || ""} onChange={(e) => set({ instructions: e.target.value })} />
          </label>
          <p className="muted small">
            之後用戶傳的文字都由 AI 依知識庫回答（關鍵字回覆仍優先）。AI 判斷要轉真人、或連續答不出來達上限時，走「AI 無法處理時」出口；沒接出口就直接轉真人客服。
          </p>
        </div>
      );

    case "goto_flow":
      return (
        <label className="field">
          <span>跳到腳本</span>
          <select value={data.flow_id ?? ""} onChange={(e) => set({ flow_id: Number(e.target.value) || undefined })}>
            <option value="">請選擇</option>
            {flows
              .filter((f) => f.id !== currentFlowId)
              .map((f) => (
                <option key={f.id} value={f.id}>
                  {f.name}
                </option>
              ))}
          </select>
        </label>
      );

    default:
      return null;
  }
}

function CampaignNodeForm({ data, set }: { data: NodeData; set: (patch: Partial<NodeData>) => void }) {
  const { bot } = useBot();
  const [campaigns] = useLoad<CampaignSummary[]>(`/bots/${bot.id}/campaigns`);
  const picked = campaigns?.find((c) => c.id === data.campaign_id);
  return (
    <div className="stack">
      <label className="field">
        <span>活動</span>
        <select value={data.campaign_id ?? ""} onChange={(e) => set({ campaign_id: Number(e.target.value) || undefined })}>
          <option value="">請選擇</option>
          {campaigns?.map((c) => (
            <option key={c.id} value={c.id}>
              {c.kind_label}：{c.name}
            </option>
          ))}
        </select>
      </label>
      {picked?.kind === "survey" ? (
        <p className="muted small">問卷會在聊天中逐題提問，填完（或已填過、活動未開放）後才走「下一步」。</p>
      ) : (
        <>
          <label className="field">
            <span>訊息文字（留空＝活動名稱）</span>
            <textarea value={data.text || ""} onChange={(e) => set({ text: e.target.value })} />
          </label>
          <label className="field">
            <span>按鈕文字</span>
            <input value={data.button_label || ""} onChange={(e) => set({ button_label: e.target.value })} />
          </label>
          <p className="muted small">傳出一個連結按鈕，打開手機活動頁（已帶用戶身分），然後繼續「下一步」。</p>
        </>
      )}
    </div>
  );
}
