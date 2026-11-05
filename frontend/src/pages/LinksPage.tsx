import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import QRCode from "qrcode";
import { api, FlowSummary, TrackLink } from "../api";
import { useBot } from "../App";
import { useLoad } from "../useLoad";

type Form = { name: string; channel: "line" | "webchat"; message: string; webchat_url: string; tags: string; params: string; flow_id: number | null };
const EMPTY: Form = { name: "", channel: "line", message: "", webchat_url: "", tags: "", params: "", flow_id: null };

function parseParams(text: string): Record<string, string> {
  return Object.fromEntries(
    text.split(/[\n,，]/).map((p) => p.split(/[=＝]/)).filter((kv) => kv.length === 2 && kv[0].trim()).map(([k, v]) => [k.trim(), v.trim()]),
  );
}

export default function LinksPage() {
  const { bot } = useBot();
  const [links, reload] = useLoad<TrackLink[]>(`/bots/${bot.id}/links`);
  const [flows] = useLoad<FlowSummary[]>(`/bots/${bot.id}/flows`);
  const [form, setForm] = useState<Form>(EMPTY);
  const [editing, setEditing] = useState<number | null>(null);
  const [error, setError] = useState("");
  const set = (patch: Partial<Form>) => setForm({ ...form, ...patch });

  const save = async () => {
    const body = {
      name: form.name, channel: form.channel, message: form.message, webchat_url: form.webchat_url,
      tags: form.tags.split(/[,，]/).map((t) => t.trim()).filter(Boolean), params: parseParams(form.params), flow_id: form.flow_id,
    };
    try {
      if (editing) await api(`/links/${editing}`, "PUT", body);
      else await api(`/bots/${bot.id}/links`, "POST", body);
      setForm(EMPTY);
      setEditing(null);
      setError("");
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="stack">
      <h1>導流工具</h1>
      <div className="grid-2">
        <form className="card stack" onSubmit={(e) => { e.preventDefault(); save(); }}>
          <h2>{editing ? "編輯導流連結" : "建立導流連結／QR"}</h2>
          <label className="field"><span>名稱（也會記成用戶的「來源」參數）</span><input value={form.name} placeholder="例如：台北門市海報、IG 限動" onChange={(e) => set({ name: e.target.value })} required /></label>
          <div className="row">
            <label className="row"><input type="radio" checked={form.channel === "line"} onChange={() => set({ channel: "line" })} /> 開啟 LINE 對話</label>
            <label className="row"><input type="radio" checked={form.channel === "webchat"} onChange={() => set({ channel: "webchat" })} /> 開啟網站 WebChat</label>
          </div>
          {form.channel === "line" ? (
            <>
              <label className="field"><span>開啟時幫用戶打好的訊息</span><input value={form.message} placeholder="我要領取優惠" onChange={(e) => set({ message: e.target.value })} /></label>
              {!bot.line_basic_id && <p className="small error">尚未設定 LINE Basic ID，連結無法開啟 LINE。到<Link to={`/bots/${bot.id}/settings`}>渠道設定</Link>填寫。</p>}
            </>
          ) : (
            <label className="field"><span>有嵌入聊天視窗的網站網址</span><input value={form.webchat_url} placeholder="https://www.example.com/" onChange={(e) => set({ webchat_url: e.target.value })} /></label>
          )}
          <label className="field"><span>加入時貼標（逗號分隔）</span><input value={form.tags} placeholder="來源-門市" onChange={(e) => set({ tags: e.target.value })} /></label>
          <label className="field"><span>加入時設定參數（每行 欄位=值）</span><textarea rows={2} value={form.params} placeholder="store=台北" onChange={(e) => set({ params: e.target.value })} /></label>
          <label className="field">
            <span>加入後執行腳本（選填）</span>
            <select value={form.flow_id ?? ""} onChange={(e) => set({ flow_id: e.target.value ? Number(e.target.value) : null })}>
              <option value="">不執行，照一般訊息處理</option>
              {flows?.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
            </select>
          </label>
          {error && <p className="error">{error}</p>}
          <div className="row">
            <button className="btn primary">{editing ? "儲存" : "建立"}</button>
            {editing && <button type="button" className="btn" onClick={() => { setEditing(null); setForm(EMPTY); }}>取消</button>}
          </div>
        </form>
        <div className="card stack muted small">
          <h2>運作方式</h2>
          <p style={{ margin: 0 }}>每個連結有一組短網址與 QR。掃描後：</p>
          <ul style={{ margin: 0, paddingLeft: 18 }}>
            <li>LINE：開啟官方帳號聊天室並打好「訊息 #代碼」，用戶按送出後就記錄來源（LINE 無法直接帶參數，所以用這個方式）。還沒加好友的人會先被引導加入。</li>
            <li>WebChat：開啟你的網站並帶上 <code>cl_ref</code> 參數，聊天視窗自動記錄來源。</li>
          </ul>
          <p style={{ margin: 0 }}>記錄來源時會貼標、寫入參數（第一次的來源會存在 <code>source</code>），也會觸發「從導流連結加入」的用戶旅程。</p>
        </div>
      </div>

      <div className="link-grid">
        {links?.map((l) => (
          <LinkCard key={l.id} link={l} onEdit={() => {
            setEditing(l.id);
            setForm({ name: l.name, channel: l.channel, message: l.message, webchat_url: l.webchat_url, tags: l.tags.join(", "), params: Object.entries(l.params).map(([k, v]) => `${k}=${v}`).join("\n"), flow_id: l.flow_id });
            window.scrollTo({ top: 0 });
          }} onDelete={async () => { if (confirm(`刪除「${l.name}」？已印出的 QR 會失效。`)) { await api(`/links/${l.id}`, "DELETE"); reload(); } }} />
        ))}
      </div>
      {links?.length === 0 && <p className="muted">還沒有導流連結。</p>}
    </div>
  );
}

function LinkCard({ link, onEdit, onDelete }: { link: TrackLink; onEdit: () => void; onDelete: () => void }) {
  const [qr, setQr] = useState("");
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    QRCode.toDataURL(link.short_url, { margin: 1, width: 280 }).then(setQr).catch(() => setQr(""));
  }, [link.short_url]);

  return (
    <div className="card stack">
      <div className="row">
        <b className="grow">{link.name}</b>
        <span className="badge">{link.channel === "line" ? "LINE" : "WebChat"}</span>
      </div>
      <div className="row" style={{ alignItems: "flex-start", flexWrap: "nowrap" }}>
        {qr && <img src={qr} alt={`${link.name} QR code`} width={112} height={112} className="qr" />}
        <div className="stack grow" style={{ gap: 6 }}>
          <div className="row small"><span className="stat-sm">{link.opens}</span> 次開啟</div>
          <div className="row small"><span className="stat-sm">{link.joins}</span> 人加入（新用戶 {link.new_contacts}）</div>
          <div className="small muted">轉換率 {link.opens ? `${Math.round((link.joins / link.opens) * 100)}%` : "—"}</div>
        </div>
      </div>
      <div className="code">{link.short_url}</div>
      {link.channel === "line" && <div className="small muted">用戶會送出：「{link.line_text}」</div>}
      {!link.destination && <div className="small error">尚未設定完成（缺少 LINE Basic ID 或網站網址），掃描會看到提示頁。</div>}
      {(link.tags.length > 0 || Object.keys(link.params).length > 0) && (
        <div className="row">
          {link.tags.map((t) => <span key={t} className="tag">{t}</span>)}
          {Object.entries(link.params).map(([k, v]) => <span key={k} className="tag">{k}={v}</span>)}
        </div>
      )}
      <div className="row">
        <button className="btn small" onClick={() => navigator.clipboard?.writeText(link.short_url).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); })}>{copied ? "已複製" : "複製網址"}</button>
        {qr && <a className="btn small" href={qr} download={`QR-${link.name}.png`}>下載 QR</a>}
        <button className="btn small" onClick={onEdit}>編輯</button>
        <button className="btn small danger" onClick={onDelete}>刪除</button>
      </div>
    </div>
  );
}
