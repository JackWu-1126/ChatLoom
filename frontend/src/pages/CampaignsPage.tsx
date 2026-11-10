import { useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, Campaign, CampaignKind, CampaignSummary, CodePool, RewardRow } from "../api";
import { useBot } from "../App";
import { useLoad } from "../useLoad";

export const KIND_INFO: Record<CampaignKind, { label: string; icon: string; desc: string }> = {
  survey: { label: "問卷表單", icon: "📝", desc: "在聊天中一問一答蒐集資料，可存參數、依選項貼標" },
  wheel: { label: "輪盤抽獎", icon: "🎡", desc: "轉盤動畫，設定獎品機率、數量與每人次數" },
  scratch: { label: "刮刮樂", icon: "🎫", desc: "用手指刮開塗層，獎品設定同輪盤" },
  stamp: { label: "集點卡", icon: "⭐", desc: "掃店內 QR 或手動發點，集滿兌換獎項" },
  checkin: { label: "每日簽到", icon: "📅", desc: "每天簽到送點數，連續簽到加碼送禮" },
  redeem: { label: "序號兌換", icon: "🔑", desc: "輸入包裝或卡片上的序號換贈品" },
  referral: { label: "好友邀請", icon: "🤝", desc: "每人一組邀請碼，朋友加入雙方都得獎" },
};

const errorText = (e: unknown) => (e instanceof Error ? e.message : String(e));

export default function CampaignsPage() {
  const { bot } = useBot();
  const navigate = useNavigate();
  const [campaigns] = useLoad<CampaignSummary[]>(`/bots/${bot.id}/campaigns`);
  const [kind, setKind] = useState<CampaignKind>("wheel");
  const [name, setName] = useState("");
  const [error, setError] = useState("");

  return (
    <div className="stack">
      <h1>行銷套件</h1>
      <form
        className="card stack"
        onSubmit={async (e) => {
          e.preventDefault();
          try {
            const c = await api<Campaign>(`/bots/${bot.id}/campaigns`, "POST", { kind, name });
            navigate(`/bots/${bot.id}/campaigns/${c.id}`);
          } catch (err) {
            setError(errorText(err));
          }
        }}
      >
        <h2>建立活動</h2>
        <div className="kind-grid" role="radiogroup" aria-label="活動類型">
          {(Object.keys(KIND_INFO) as CampaignKind[]).map((k) => (
            <button
              type="button"
              key={k}
              role="radio"
              aria-checked={kind === k}
              className={`kind-option${kind === k ? " picked" : ""}`}
              onClick={() => setKind(k)}
            >
              <span className="kind-icon" aria-hidden>{KIND_INFO[k].icon}</span>
              <b>{KIND_INFO[k].label}</b>
              <span className="muted small">{KIND_INFO[k].desc}</span>
            </button>
          ))}
        </div>
        <div className="row">
          <input className="grow" placeholder={`活動名稱，例如「週年慶${KIND_INFO[kind].label}」`} value={name} onChange={(e) => setName(e.target.value)} required />
          <button className="btn primary">建立{KIND_INFO[kind].label}</button>
        </div>
        {error && <p className="error">{error}</p>}
      </form>

      <div className="card">
        <div className="table-wrap">
          <table>
            <thead><tr><th>活動</th><th>類型</th><th>狀態</th><th>參加人數</th><th>建立</th></tr></thead>
            <tbody>
              {campaigns?.map((c) => (
                <tr key={c.id} className="clickable" onClick={() => navigate(`/bots/${bot.id}/campaigns/${c.id}`)}>
                  <td><Link to={`/bots/${bot.id}/campaigns/${c.id}`} onClick={(e) => e.stopPropagation()}>{c.name}</Link></td>
                  <td>{KIND_INFO[c.kind].icon} {c.kind_label}</td>
                  <td>{c.closed_reason ? <span className="badge">{c.closed_reason}</span> : <span className="badge open">進行中</span>}</td>
                  <td>{c.participants}</td>
                  <td className="muted small">{new Date(c.created_at).toLocaleDateString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {campaigns?.length === 0 && <p className="muted">還沒有活動。選一種類型開始吧。</p>}
      </div>

      <CodePools />

      <div className="card stack small muted">
        <h2>怎麼讓顧客參加？</h2>
        <p style={{ margin: 0 }}>
          在<Link to={`/bots/${bot.id}/flows`}>機器人腳本</Link>放「行銷活動」節點，再用關鍵字回覆、歡迎腳本或推播導流。問卷會直接在聊天中進行；其他活動會傳出「立即參加」按鈕，打開手機活動頁（連結已帶用戶身分）。
        </p>
        <p style={{ margin: 0 }}>聊天指令：「邀請碼 XXXX」使用好友邀請碼、「集點 XXXX」集點卡代碼、「序號 XXXX」兌換序號。</p>
      </div>
    </div>
  );
}

function CodePools() {
  const { bot } = useBot();
  const [pools, reload] = useLoad<CodePool[]>(`/bots/${bot.id}/code-pools`);
  const [name, setName] = useState("");
  const [target, setTarget] = useState<number | null>(null);
  const [codes, setCodes] = useState("");
  const [status, setStatus] = useState("");

  return (
    <div className="card stack">
      <h2>序號池</h2>
      <p className="muted small">匯入折扣碼或序號。可當作「序號」獎項自動發放，也可給「序號兌換」活動驗證顧客輸入的序號。</p>
      <form className="row" onSubmit={async (e) => { e.preventDefault(); await api(`/bots/${bot.id}/code-pools`, "POST", { name }); setName(""); reload(); }}>
        <input className="grow" placeholder="序號池名稱，例如「11 月折扣碼」" value={name} onChange={(e) => setName(e.target.value)} required />
        <button className="btn">新增序號池</button>
      </form>
      {status && <p className="muted small">{status}</p>}
      {pools?.map((p) => (
        <div key={p.id} className="list-item">
          <div className="row">
            <b className="grow">{p.name}</b>
            <span className="muted small">已用 {p.used} / 共 {p.total}（剩 {p.total - p.used}）</span>
            <button className="btn small" onClick={() => setTarget(target === p.id ? null : p.id)}>匯入序號</button>
            <button className="btn small danger" onClick={async () => { if (confirm(`刪除序號池「${p.name}」？使用它的獎項會無法發放。`)) { await api(`/code-pools/${p.id}`, "DELETE"); reload(); } }}>刪除</button>
          </div>
          {target === p.id && (
            <form
              className="stack"
              onSubmit={async (e) => {
                e.preventDefault();
                const list = codes.split(/[\s,，]+/).filter(Boolean);
                try {
                  const r = await api<CodePool & { added: number }>(`/code-pools/${p.id}/codes`, "POST", { codes: list });
                  setStatus(`「${p.name}」新增 ${r.added} 組（重複的已略過）`);
                  setCodes("");
                  setTarget(null);
                  reload();
                } catch (err) {
                  setStatus(errorText(err));
                }
              }}
            >
              <textarea rows={5} placeholder={"每行一組，或用逗號、空白分隔\nSALE-0001\nSALE-0002"} value={codes} onChange={(e) => setCodes(e.target.value)} aria-label="序號清單" />
              <div className="row"><button className="btn primary" disabled={!codes.trim()}>匯入</button></div>
            </form>
          )}
        </div>
      ))}
    </div>
  );
}

/** Point balances and prizes for one contact; used in the contact detail panel. */
export function ContactLoyalty({ contactId }: { contactId: number }) {
  const [data, reload] = useLoad<{ cards: { id: number; name: string; balance: number }[]; rewards: RewardRow[] }>(`/contacts/${contactId}/campaigns`);
  const [error, setError] = useState("");
  if (!data || (data.cards.length === 0 && data.rewards.length === 0)) return null;

  const adjust = async (cardId: number, delta: number) => {
    try {
      await api(`/campaigns/${cardId}/points`, "POST", { contact_id: contactId, delta, reason: delta > 0 ? "客服發點" : "客服扣點" });
      setError("");
      reload();
    } catch (e) {
      setError(errorText(e));
    }
  };

  return (
    <div className="stack">
      {data.cards.length > 0 && <h3>集點卡</h3>}
      {data.cards.map((c) => (
        <div key={c.id} className="row small">
          <span className="grow">{c.name}</span>
          <b>{c.balance} 點</b>
          <button className="btn small" aria-label={`${c.name} 扣 1 點`} onClick={() => adjust(c.id, -1)}>－1</button>
          <button className="btn small" aria-label={`${c.name} 加 1 點`} onClick={() => adjust(c.id, 1)}>＋1</button>
        </div>
      ))}
      {error && <p className="error small">{error}</p>}
      {data.rewards.length > 0 && <h3>獲得的獎品</h3>}
      {data.rewards.map((r) => (
        <div key={r.id} className="row small">
          <span className="grow">{r.name}{r.code && <span className="muted">（{r.code}）</span>}</span>
          <RedeemControl reward={r} onChanged={reload} />
        </div>
      ))}
    </div>
  );
}

/** 核銷 is one way: once used the button becomes「撤銷核銷」, which asks first. Buttons are locked while a request is running. */
export function RedeemControl({ reward, onChanged, withDate }: { reward: RewardRow; onChanged: () => void; withDate?: boolean }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const lock = useRef(false);
  const run = async (action: "redeem" | "unredeem") => {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    try {
      await api(`/rewards/${reward.id}/${action}`, "POST");
      setError("");
      onChanged();
    } catch (e) {
      setError(errorText(e));
    } finally {
      lock.current = false;
      setBusy(false);
    }
  };
  return (
    <span className="row small">
      {reward.redeemed_at ? (
        <>
          <span>{withDate ? `已核銷 ${new Date(reward.redeemed_at).toLocaleDateString()}` : "已核銷"}</span>
          <button
            className="btn small"
            disabled={busy}
            onClick={() => {
              if (window.confirm(`確定要撤銷「${reward.name}」的核銷嗎？撤銷後這份獎品會回到「未核銷」，顧客可以再使用一次。`)) run("unredeem");
            }}
          >
            撤銷核銷
          </button>
        </>
      ) : (
        <button className="btn small primary" disabled={busy} title="標記為已使用" onClick={() => run("redeem")}>核銷</button>
      )}
      {error && <span className="error">{error}</span>}
    </span>
  );
}
