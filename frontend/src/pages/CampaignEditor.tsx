import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import QRCode from "qrcode";
import {
  api, Campaign, CampaignReport, CampaignSettings, CampaignSummary, CodePool, download, Prize, PrizeKind, RewardRow, SurveyQuestion,
} from "../api";
import { useBot } from "../App";
import { useLoad } from "../useLoad";
import { KIND_INFO } from "./CampaignsPage";

type Tab = "settings" | "prizes" | "report" | "rewards";

const errorText = (e: unknown) => (e instanceof Error ? e.message : String(e));

function toLocalInput(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

const fromLocalInput = (v: string) => (v ? new Date(v).toISOString() : null);
const num = (v: string) => (v === "" ? 0 : Math.max(0, Number(v)));

export default function CampaignEditor() {
  const { bot } = useBot();
  const { campaignId } = useParams();
  const navigate = useNavigate();
  const [campaign, reload, loadError] = useLoad<Campaign>(`/campaigns/${campaignId}`);
  const [tab, setTab] = useState<Tab>("settings");

  if (loadError) return <p className="error">{loadError}</p>;
  if (!campaign) return <p className="muted">載入中…</p>;
  const info = KIND_INFO[campaign.kind];
  const tabs: { id: Tab; label: string }[] = [
    { id: "settings", label: "設定" },
    { id: "prizes", label: "獎項" },
    { id: "report", label: "報表" },
    { id: "rewards", label: "得獎名單" },
  ];

  return (
    <div className="stack">
      <div className="row">
        <Link to={`/bots/${bot.id}/campaigns`}>← 行銷套件</Link>
      </div>
      <div className="row">
        <h1 className="grow" style={{ margin: 0 }}>{info.icon} {campaign.name}</h1>
        {campaign.closed_reason ? <span className="badge">{campaign.closed_reason}</span> : <span className="badge open">進行中</span>}
        <button
          className="btn small"
          onClick={async () => {
            if (!confirm("清除所有參加紀錄、點數與已發獎品紀錄？（已發出的序號不會收回）")) return;
            await api(`/campaigns/${campaign.id}/reset`, "POST");
            reload();
          }}
        >
          重置紀錄
        </button>
        <button
          className="btn small danger"
          onClick={async () => {
            if (!confirm(`刪除「${campaign.name}」與所有紀錄？`)) return;
            await api(`/campaigns/${campaign.id}`, "DELETE");
            navigate(`/bots/${bot.id}/campaigns`);
          }}
        >
          刪除
        </button>
      </div>
      <div className="tabs card" role="tablist">
        {tabs.map((t) => (
          <button key={t.id} role="tab" aria-selected={tab === t.id} className={tab === t.id ? "active" : ""} onClick={() => setTab(t.id)}>
            {t.label}
          </button>
        ))}
      </div>
      {tab === "settings" && <SettingsTab campaign={campaign} onSaved={reload} />}
      {tab === "prizes" && <PrizesTab campaign={campaign} onSaved={reload} />}
      {tab === "report" && <ReportTab campaign={campaign} />}
      {tab === "rewards" && <RewardsTab campaign={campaign} />}
    </div>
  );
}

// ---- settings ----------------------------------------------------------------

function SettingsTab({ campaign, onSaved }: { campaign: Campaign; onSaved: () => Promise<void> }) {
  const { bot } = useBot();
  const [name, setName] = useState(campaign.name);
  const [active, setActive] = useState(campaign.active);
  const [startsAt, setStartsAt] = useState(toLocalInput(campaign.starts_at));
  const [endsAt, setEndsAt] = useState(toLocalInput(campaign.ends_at));
  const [settings, setSettings] = useState<CampaignSettings>(campaign.settings);
  const [status, setStatus] = useState("");
  const [campaigns] = useLoad<CampaignSummary[]>(`/bots/${bot.id}/campaigns`);
  const [pools] = useLoad<CodePool[]>(`/bots/${bot.id}/code-pools`);

  useEffect(() => setSettings(campaign.settings), [campaign.settings]);
  const set = (patch: Partial<CampaignSettings>) => setSettings({ ...settings, ...patch });
  const stampCards = campaigns?.filter((c) => c.kind === "stamp") ?? [];

  const save = async () => {
    try {
      await api(`/campaigns/${campaign.id}`, "PATCH", {
        name, active, starts_at: fromLocalInput(startsAt), ends_at: fromLocalInput(endsAt), settings,
      });
      await onSaved();
      setStatus("已儲存");
    } catch (e) {
      setStatus(errorText(e));
    }
  };

  const prizeSelect = (label: string, value: number | null | undefined, onChange: (id: number | null) => void) => (
    <label className="field">
      <span>{label}</span>
      <select value={value ?? ""} onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)}>
        <option value="">不送獎品</option>
        {campaign.prizes.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
      </select>
      {campaign.prizes.length === 0 && <span className="small">先到「獎項」分頁新增獎品</span>}
    </label>
  );

  return (
    <form className="stack" onSubmit={(e) => { e.preventDefault(); save(); }}>
      {status && <p className="muted">{status}</p>}
      <div className="grid-2">
        <div className="card stack">
          <h2>基本設定</h2>
          <label className="field"><span>活動名稱</span><input value={name} onChange={(e) => setName(e.target.value)} required /></label>
          <label className="row"><input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} /><span>開放參加</span></label>
          <div className="grid-2" style={{ gap: 8 }}>
            <label className="field"><span>開始時間（留空＝立即）</span><input type="datetime-local" value={startsAt} onChange={(e) => setStartsAt(e.target.value)} /></label>
            <label className="field"><span>結束時間（留空＝不結束）</span><input type="datetime-local" value={endsAt} onChange={(e) => setEndsAt(e.target.value)} /></label>
          </div>
          <label className="field">
            <span>{campaign.kind === "survey" ? "開始前的說明（聊天中先傳這段）" : "活動說明（顯示在活動頁上方）"}</span>
            <textarea value={settings.intro || ""} onChange={(e) => set({ intro: e.target.value })} />
          </label>
          {campaign.kind !== "survey" && (
            <label className="row">
              <span>活動頁主色</span>
              <input type="color" style={{ width: 56, padding: 2 }} value={settings.color || "#1f6f5c"} onChange={(e) => set({ color: e.target.value })} />
            </label>
          )}
        </div>

        <div className="card stack">
          <h2>{KIND_INFO[campaign.kind].label}設定</h2>
          {(campaign.kind === "wheel" || campaign.kind === "scratch") && (
            <>
              <label className="field"><span>每人每天可玩次數（0＝不限）</span><input type="number" min={0} value={settings.plays_per_day ?? 1} onChange={(e) => set({ plays_per_day: num(e.target.value) })} /></label>
              <label className="field"><span>每人總共可玩次數（0＝不限）</span><input type="number" min={0} value={settings.plays_total ?? 0} onChange={(e) => set({ plays_total: num(e.target.value) })} /></label>
              <p className="muted small">中獎機率與數量在「獎項」分頁設定。加一個「銘謝惠顧」獎項當作沒中的格子。</p>
            </>
          )}
          {campaign.kind === "checkin" && (
            <>
              <label className="field">
                <span>簽到送點到哪張集點卡</span>
                <select value={settings.stamp_campaign_id ?? ""} onChange={(e) => set({ stamp_campaign_id: e.target.value ? Number(e.target.value) : null })}>
                  <option value="">不送點</option>
                  {stampCards.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                </select>
              </label>
              <label className="field"><span>每次簽到送幾點</span><input type="number" min={0} value={settings.points_per_day ?? 1} onChange={(e) => set({ points_per_day: num(e.target.value) })} /></label>
              <label className="field"><span>每連續幾天加碼送禮（0＝不送）</span><input type="number" min={0} value={settings.streak_days ?? 0} onChange={(e) => set({ streak_days: num(e.target.value) })} /></label>
              {prizeSelect("連續簽到的加碼獎品", settings.streak_prize_id, (id) => set({ streak_prize_id: id }))}
            </>
          )}
          {campaign.kind === "redeem" && (
            <>
              <label className="field">
                <span>驗證用的序號池</span>
                <select value={settings.code_pool_id ?? ""} onChange={(e) => set({ code_pool_id: e.target.value ? Number(e.target.value) : null })}>
                  <option value="">請選擇</option>
                  {pools?.map((p) => <option key={p.id} value={p.id}>{p.name}（剩 {p.total - p.used}）</option>)}
                </select>
              </label>
              <p className="muted small">顧客輸入池中未使用的序號，就會獲得「獎項」分頁的第一個獎品。可在活動頁或聊天輸入「序號 XXXX」。同一人每天最多錯 10 次。</p>
            </>
          )}
          {campaign.kind === "referral" && (
            <>
              <label className="field"><span>每人最多邀請幾位（0＝不限）</span><input type="number" min={0} value={settings.max_invites ?? 0} onChange={(e) => set({ max_invites: num(e.target.value) })} /></label>
              {prizeSelect("被邀請的朋友獲得", settings.invitee_prize_id, (id) => set({ invitee_prize_id: id }))}
              {prizeSelect("邀請人獲得", settings.inviter_prize_id, (id) => set({ inviter_prize_id: id }))}
              <label className="field"><span>網站聊天室網址（選填，給沒有 LINE 的朋友）</span><input value={settings.webchat_url || ""} placeholder="https://www.example.com/" onChange={(e) => set({ webchat_url: e.target.value })} /></label>
              {!bot.line_basic_id && <p className="small error">尚未設定 LINE Basic ID，邀請頁無法一鍵開啟 LINE。到<Link to={`/bots/${bot.id}/settings`}>渠道設定</Link>填寫。</p>}
              <p className="muted small">朋友在聊天室輸入「邀請碼 XXXX」即完成邀請；只限還沒用過邀請碼、且在活動開始後加入的用戶。</p>
            </>
          )}
          {campaign.kind === "stamp" && <ClaimKeys campaign={campaign} settings={settings} set={set} />}
          {campaign.kind === "survey" && (
            <>
              <label className="row"><input type="checkbox" checked={!!settings.once} onChange={(e) => set({ once: e.target.checked })} /><span>每人只能填一次</span></label>
              <label className="field"><span>完成後回覆</span><input value={settings.thanks || ""} onChange={(e) => set({ thanks: e.target.value })} /></label>
              {prizeSelect("填完送獎品", settings.prize_id, (id) => set({ prize_id: id }))}
            </>
          )}
        </div>
      </div>

      {campaign.kind === "survey" && <QuestionsEditor questions={settings.questions || []} onChange={(questions) => set({ questions })} />}

      <div className="row">
        <button className="btn primary">儲存設定</button>
        <Link className="btn" to={`/bots/${bot.id}/flows`}>到機器人腳本放「行銷活動」節點</Link>
      </div>
    </form>
  );
}

function ClaimKeys({ campaign, settings, set }: { campaign: Campaign; settings: CampaignSettings; set: (p: Partial<CampaignSettings>) => void }) {
  const { bot } = useBot();
  const keys = settings.claim_keys || [];
  const update = (i: number, patch: Partial<(typeof keys)[number]>) => set({ claim_keys: keys.map((k, j) => (j === i ? { ...k, ...patch } : k)) });

  return (
    <div className="stack">
      <p className="muted small">集點方式：①在用戶資料或客服收件匣手動發點；②建立集點代碼印成 QR 放門市，顧客掃描後在聊天室送出「集點 代碼」（每個代碼每人每天一次）；③其他活動的「點數」獎項、每日簽到。</p>
      {keys.map((k, i) => (
        <div key={i} className="row">
          <input className="grow" placeholder="用途，例如「台北門市」" value={k.label} onChange={(e) => update(i, { label: e.target.value })} aria-label="代碼用途" />
          <input type="number" min={1} style={{ width: 70 }} value={k.points} onChange={(e) => update(i, { points: Math.max(1, Number(e.target.value)) })} aria-label="點數" />
          <span className="small muted">點</span>
          <code className="small">{k.key || "（儲存後產生）"}</code>
          <button type="button" className="btn small danger" onClick={() => set({ claim_keys: keys.filter((_, j) => j !== i) })}>刪除</button>
        </div>
      ))}
      <button type="button" className="btn" onClick={() => set({ claim_keys: [...keys, { key: "", points: 1, label: "" }] })}>＋ 新增集點代碼</button>
      {campaign.claim_links && campaign.claim_links.length > 0 && (
        <div className="qr-grid">
          {campaign.claim_links.map((l) => <ClaimQr key={l.key} label={l.label || l.key} text={l.text} link={l.line_link} />)}
        </div>
      )}
      {!bot.line_basic_id && keys.length > 0 && (
        <p className="small error">尚未設定 LINE Basic ID，無法產生 QR code。到<Link to={`/bots/${bot.id}/settings`}>渠道設定</Link>填寫後，這裡會出現可列印的 QR。</p>
      )}
    </div>
  );
}

function ClaimQr({ label, text, link }: { label: string; text: string; link: string }) {
  const [src, setSrc] = useState("");
  useEffect(() => {
    if (link) QRCode.toDataURL(link, { margin: 1, width: 240 }).then(setSrc).catch(() => setSrc(""));
  }, [link]);
  return (
    <div className="list-item small" style={{ alignItems: "center", textAlign: "center" }}>
      <b>{label}</b>
      {src ? <img src={src} alt={`集點 QR：${label}`} width={160} height={160} /> : null}
      <span className="muted">聊天輸入「{text}」</span>
      {src && <a href={src} download={`集點-${label}.png`}>下載 QR</a>}
    </div>
  );
}

const Q_TYPES: { id: SurveyQuestion["type"]; label: string }[] = [
  { id: "text", label: "文字" },
  { id: "choice", label: "選擇題" },
  { id: "email", label: "Email" },
  { id: "phone", label: "電話" },
  { id: "number", label: "數字" },
];

function QuestionsEditor({ questions, onChange }: { questions: SurveyQuestion[]; onChange: (q: SurveyQuestion[]) => void }) {
  const update = (i: number, patch: Partial<SurveyQuestion>) => onChange(questions.map((q, j) => (j === i ? { ...q, ...patch } : q)));
  const move = (i: number, d: number) => {
    const next = [...questions];
    [next[i], next[i + d]] = [next[i + d], next[i]];
    onChange(next);
  };

  return (
    <div className="card stack">
      <h2>題目</h2>
      <p className="muted small">在聊天中依序提問。選擇題會顯示成按鈕；可把答案存到用戶參數（之後可用 {"{{param.欄位}}"} 和條件分流），選項也能貼標。</p>
      {questions.map((q, i) => (
        <div key={q.id} className="list-item">
          <div className="row">
            <b>{i + 1}.</b>
            <input className="grow" value={q.title} placeholder="題目" onChange={(e) => update(i, { title: e.target.value })} aria-label={`第 ${i + 1} 題題目`} />
            <select style={{ width: "auto" }} value={q.type} onChange={(e) => update(i, { type: e.target.value as SurveyQuestion["type"], options: e.target.value === "choice" ? q.options || [{ label: "選項 1" }] : undefined })} aria-label="題型">
              {Q_TYPES.map((t) => <option key={t.id} value={t.id}>{t.label}</option>)}
            </select>
          </div>
          <div className="row">
            <input className="grow" value={q.param || ""} placeholder="答案存到參數（選填，例如 phone）" onChange={(e) => update(i, { param: e.target.value })} aria-label="存到參數" />
            <button type="button" className="btn small" disabled={i === 0} onClick={() => move(i, -1)} aria-label="上移">↑</button>
            <button type="button" className="btn small" disabled={i === questions.length - 1} onClick={() => move(i, 1)} aria-label="下移">↓</button>
            <button type="button" className="btn small danger" onClick={() => onChange(questions.filter((_, j) => j !== i))}>刪除題目</button>
          </div>
          {q.type === "choice" && (
            <div className="stack" style={{ paddingLeft: 20 }}>
              {(q.options || []).map((o, oi) => (
                <div key={oi} className="row">
                  <input className="grow" value={o.label} placeholder="選項（LINE 按鈕最多 20 字）" onChange={(e) => update(i, { options: q.options!.map((x, j) => (j === oi ? { ...x, label: e.target.value } : x)) })} aria-label={`選項 ${oi + 1}`} />
                  <input className="grow" value={(o.tags || []).join(",")} placeholder="選了就貼標（逗號分隔）" onChange={(e) => update(i, { options: q.options!.map((x, j) => (j === oi ? { ...x, tags: e.target.value.split(/[,，]/).map((t) => t.trim()).filter(Boolean) } : x)) })} aria-label={`選項 ${oi + 1} 標籤`} />
                  <button type="button" className="btn small danger" onClick={() => update(i, { options: q.options!.filter((_, j) => j !== oi) })} aria-label="刪除選項">×</button>
                </div>
              ))}
              <div className="row"><button type="button" className="btn small" onClick={() => update(i, { options: [...(q.options || []), { label: `選項 ${(q.options?.length || 0) + 1}` }] })}>＋ 選項</button></div>
            </div>
          )}
        </div>
      ))}
      <div className="row">
        <button type="button" className="btn" onClick={() => onChange([...questions, { id: `q${Date.now().toString(36)}`, title: "", type: "text" }])}>＋ 新增題目</button>
      </div>
    </div>
  );
}

// ---- prizes --------------------------------------------------------------------

const PRIZE_KINDS: { id: PrizeKind; label: string }[] = [
  { id: "text", label: "一般獎品（顯示使用說明）" },
  { id: "code", label: "序號／折扣碼（從序號池發）" },
  { id: "points", label: "集點卡點數" },
  { id: "none", label: "銘謝惠顧（沒中）" },
];

type PrizeForm = Omit<Prize, "id" | "awarded" | "codes_left">;
const EMPTY_PRIZE: PrizeForm = { name: "", kind: "text", message: "", weight: 1, quantity: null, cost: 0, code_pool_id: null, points: 0, points_campaign_id: null };

function PrizesTab({ campaign, onSaved }: { campaign: Campaign; onSaved: () => Promise<void> }) {
  const { bot } = useBot();
  const [editing, setEditing] = useState<number | null>(null);
  const [form, setForm] = useState<PrizeForm>(EMPTY_PRIZE);
  const [error, setError] = useState("");
  const [pools] = useLoad<CodePool[]>(`/bots/${bot.id}/code-pools`);
  const [campaigns] = useLoad<CampaignSummary[]>(`/bots/${bot.id}/campaigns`);
  const isDraw = campaign.kind === "wheel" || campaign.kind === "scratch";
  const isStamp = campaign.kind === "stamp";
  const totalWeight = campaign.prizes.reduce((s, p) => s + (p.weight > 0 ? p.weight : 0), 0) || 1;
  const set = (patch: Partial<PrizeForm>) => setForm({ ...form, ...patch });

  const save = async () => {
    try {
      if (editing) await api(`/prizes/${editing}`, "PUT", form);
      else await api(`/campaigns/${campaign.id}/prizes`, "POST", form);
      setEditing(null);
      setForm(EMPTY_PRIZE);
      setError("");
      await onSaved();
    } catch (e) {
      setError(errorText(e));
    }
  };

  return (
    <div className="stack">
      <div className="card">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>獎項</th><th>類型</th>
                {isDraw && <th>機率</th>}
                {isStamp && <th>所需點數</th>}
                <th>已發／數量</th><th />
              </tr>
            </thead>
            <tbody>
              {campaign.prizes.map((p) => (
                <tr key={p.id}>
                  <td><b>{p.name}</b>{p.message && <div className="small muted">{p.message}</div>}</td>
                  <td className="small">{PRIZE_KINDS.find((k) => k.id === p.kind)?.label.split("（")[0]}{p.kind === "code" && p.codes_left !== undefined && <div className="muted">序號剩 {p.codes_left}</div>}{p.kind === "points" && <div className="muted">{p.points} 點</div>}</td>
                  {isDraw && <td>{p.weight > 0 ? `${((p.weight / totalWeight) * 100).toFixed(1)}%` : "—"}</td>}
                  {isStamp && <td>{p.cost}</td>}
                  <td>{p.kind === "none" ? "—" : `${p.awarded} / ${p.quantity ?? "不限"}`}</td>
                  <td>
                    <div className="row" style={{ flexWrap: "nowrap" }}>
                      <button className="btn small" onClick={() => { setEditing(p.id); setForm({ name: p.name, kind: p.kind, message: p.message, weight: p.weight, quantity: p.quantity, cost: p.cost, code_pool_id: p.code_pool_id, points: p.points, points_campaign_id: p.points_campaign_id }); }}>編輯</button>
                      <button className="btn small danger" onClick={async () => { if (confirm(`刪除獎項「${p.name}」？`)) { await api(`/prizes/${p.id}`, "DELETE"); onSaved(); } }}>刪除</button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {campaign.prizes.length === 0 && <p className="muted">還沒有獎項。</p>}
        {isDraw && <p className="muted small">機率＝權重 ÷ 所有權重總和。獎品數量用完後，會自動從抽獎中移除。</p>}
      </div>

      <form className="card stack" onSubmit={(e) => { e.preventDefault(); save(); }}>
        <h2>{editing ? "編輯獎項" : "新增獎項"}</h2>
        <div className="grid-2" style={{ gap: 12 }}>
          <label className="field"><span>獎項名稱</span><input value={form.name} onChange={(e) => set({ name: e.target.value })} required /></label>
          <label className="field">
            <span>類型</span>
            <select value={form.kind} onChange={(e) => set({ kind: e.target.value as PrizeKind })}>
              {PRIZE_KINDS.filter((k) => k.id !== "none" || isDraw).map((k) => <option key={k.id} value={k.id}>{k.label}</option>)}
            </select>
          </label>
          {form.kind === "code" && (
            <label className="field">
              <span>從哪個序號池發</span>
              <select value={form.code_pool_id ?? ""} onChange={(e) => set({ code_pool_id: e.target.value ? Number(e.target.value) : null })} required>
                <option value="">請選擇</option>
                {pools?.map((p) => <option key={p.id} value={p.id}>{p.name}（剩 {p.total - p.used}）</option>)}
              </select>
            </label>
          )}
          {form.kind === "points" && (
            <>
              <label className="field">
                <span>送到哪張集點卡</span>
                <select value={form.points_campaign_id ?? ""} onChange={(e) => set({ points_campaign_id: e.target.value ? Number(e.target.value) : null })} required>
                  <option value="">請選擇</option>
                  {campaigns?.filter((c) => c.kind === "stamp").map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                </select>
              </label>
              <label className="field"><span>點數</span><input type="number" min={1} value={form.points} onChange={(e) => set({ points: num(e.target.value) })} required /></label>
            </>
          )}
          {isDraw && <label className="field"><span>權重（越大越容易中）</span><input type="number" min={0} step="any" value={form.weight} onChange={(e) => set({ weight: num(e.target.value) })} /></label>}
          {isStamp && <label className="field"><span>兌換所需點數</span><input type="number" min={0} value={form.cost} onChange={(e) => set({ cost: num(e.target.value) })} /></label>}
          {form.kind !== "none" && (
            <label className="field">
              <span>數量上限（留空＝不限）</span>
              <input type="number" min={0} value={form.quantity ?? ""} onChange={(e) => set({ quantity: e.target.value === "" ? null : num(e.target.value) })} />
            </label>
          )}
        </div>
        {form.kind !== "none" && (
          <label className="field"><span>使用說明（隨獎品一起傳給顧客）</span><textarea value={form.message} placeholder="例如：結帳時出示此訊息，限 12/31 前使用" onChange={(e) => set({ message: e.target.value })} /></label>
        )}
        {error && <p className="error">{error}</p>}
        <div className="row">
          <button className="btn primary">{editing ? "儲存" : "新增獎項"}</button>
          {editing && <button type="button" className="btn" onClick={() => { setEditing(null); setForm(EMPTY_PRIZE); }}>取消</button>}
        </div>
      </form>
    </div>
  );
}

// ---- report ----------------------------------------------------------------------

function Bar({ value, max, label, count }: { value: number; max: number; label: string; count: string }) {
  return (
    <div className="day-row small" style={{ gridTemplateColumns: "minmax(60px, 140px) 1fr 48px" }}>
      <span className="muted" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={label}>{label}</span>
      <div className="day-bar" style={{ width: `${max ? (value / max) * 100 : 0}%` }}><span className="seg ok" style={{ flex: 1 }} /></div>
      <span>{count}</span>
    </div>
  );
}

function ReportTab({ campaign }: { campaign: Campaign }) {
  const [report] = useLoad<CampaignReport>(`/campaigns/${campaign.id}/report`);
  const [error, setError] = useState("");
  if (!report) return <p className="muted">載入中…</p>;
  const maxDay = Math.max(1, ...report.daily.map((d) => d.entries));

  return (
    <div className="stack">
      <div className="row">
        <button className="btn primary" onClick={() => download(`/campaigns/${campaign.id}/export.csv`, `${campaign.name}-參加名單.csv`).catch((e) => setError(errorText(e)))}>
          匯出參加名單（CSV）
        </button>
        {error && <span className="error">{error}</span>}
      </div>
      <div className="grid-4">
        <div className="card"><div className="muted small">參加人數</div><div className="stat">{report.participants}</div></div>
        <div className="card"><div className="muted small">參加次數</div><div className="stat">{report.entries}</div></div>
        <div className="card"><div className="muted small">發出獎品</div><div className="stat">{report.rewards}</div></div>
        <div className="card"><div className="muted small">已核銷</div><div className="stat">{report.redeemed}</div></div>
      </div>
      {report.points && (
        <div className="grid-4">
          <div className="card"><div className="muted small">發出點數</div><div className="stat">{report.points.issued}</div></div>
          <div className="card"><div className="muted small">兌換用掉</div><div className="stat">{report.points.spent}</div></div>
          <div className="card"><div className="muted small">持卡人數</div><div className="stat">{report.points.holders}</div></div>
        </div>
      )}
      <div className="grid-2">
        <div className="card stack">
          <h2>每日參加</h2>
          {report.daily.length === 0 && <p className="muted small">還沒有人參加。</p>}
          {report.daily.map((d) => <Bar key={d.date} label={d.date.slice(5)} value={d.entries} max={maxDay} count={`${d.entries}`} />)}
        </div>
        <div className="card stack">
          <h2>獎品發放</h2>
          {report.prizes.filter((p) => p.kind !== "none").map((p) => (
            <Bar key={p.id} label={p.name} value={p.awarded} max={p.quantity ?? Math.max(p.awarded, 1)} count={`${p.awarded}${p.quantity != null ? `/${p.quantity}` : ""}`} />
          ))}
          {report.prizes.length === 0 && <p className="muted small">沒有獎項。</p>}
          <h2>動作</h2>
          {report.by_kind.map((k) => <div key={k.kind} className="row small"><span className="grow">{k.label}</span><b>{k.count}</b></div>)}
        </div>
      </div>
      {report.questions && (
        <div className="card stack">
          <h2>問卷結果</h2>
          {report.questions.map((q) => (
            <div key={q.id} className="stack" style={{ gap: 4 }}>
              <b>{q.title}</b>
              <span className="muted small">{q.answered} 人回答</span>
              {q.options.map((o) => <Bar key={o.label} label={o.label} value={o.count} max={Math.max(1, q.answered)} count={`${o.count}`} />)}
            </div>
          ))}
          <p className="muted small">文字題的完整答案請匯出 CSV。</p>
        </div>
      )}
      {report.top_inviters && (
        <div className="card stack">
          <h2>邀請排行</h2>
          {report.top_inviters.length === 0 && <p className="muted small">還沒有成功邀請。</p>}
          {report.top_inviters.map((t, i) => <div key={t.contact_id} className="row small"><span className="grow">{i + 1}. {t.name}</span><b>{t.count} 位</b></div>)}
        </div>
      )}
    </div>
  );
}

// ---- rewards -----------------------------------------------------------------------

function RewardsTab({ campaign }: { campaign: Campaign }) {
  const [rows, reload] = useLoad<RewardRow[]>(`/campaigns/${campaign.id}/rewards`);
  const [q, setQ] = useState("");
  const shown = rows?.filter((r) => !q || r.code.toLowerCase().includes(q.toLowerCase()) || (r.contact_name || "").includes(q));

  return (
    <div className="card stack">
      <div className="row">
        <h2 className="grow" style={{ margin: 0 }}>得獎名單（{rows?.length ?? 0}）</h2>
        <input style={{ width: 220 }} placeholder="搜尋序號或名稱" value={q} onChange={(e) => setQ(e.target.value)} aria-label="搜尋得獎名單" />
      </div>
      <p className="muted small">顧客到店出示獎品時，按「核銷」標記為已使用，避免重複兌換。</p>
      <div className="table-wrap">
        <table>
          <thead><tr><th>時間</th><th>用戶</th><th>獎品</th><th>序號</th><th>狀態</th></tr></thead>
          <tbody>
            {shown?.map((r) => (
              <tr key={r.id}>
                <td className="small muted">{new Date(r.created_at).toLocaleString()}</td>
                <td>{r.contact_name}</td>
                <td>{r.name}</td>
                <td><code>{r.code}</code></td>
                <td>
                  <button className={`btn small${r.redeemed_at ? "" : " primary"}`} onClick={async () => { await api(`/rewards/${r.id}/redeem`, "POST"); reload(); }}>
                    {r.redeemed_at ? `已核銷 ${new Date(r.redeemed_at).toLocaleDateString()}` : "核銷"}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows?.length === 0 && <p className="muted">還沒有人得獎。</p>}
    </div>
  );
}
