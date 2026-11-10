import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, ApiError, Contact, InboxStatus, Message, TeamMember } from "../api";
import { useBot, useMe } from "../App";
import { CHANNEL_LABEL, messagePreview, StatusBadge, TagEditor } from "../components";
import { ContactLoyalty } from "./CampaignsPage";
import { useLoad } from "../useLoad";

interface Row {
  contact: Contact;
  last_message: Message;
}

const FILTERS: { value: string; label: string }[] = [
  { value: "", label: "全部" },
  { value: "pending", label: "等待中" },
  { value: "open", label: "處理中" },
  { value: "bot", label: "機器人" },
  { value: "closed", label: "已結案" },
];

const SENDER_LABEL: Record<string, string> = { bot: "機器人", agent: "客服", broadcast: "推播", journey: "旅程" };

export default function InboxPage() {
  const { bot } = useBot();
  // ?contact=<id> (e.g. from AI analytics) opens that conversation under the「全部」filter.
  const [params] = useSearchParams();
  const linked = Number(params.get("contact")) || null;
  const me = useMe();
  const [filter, setFilter] = useState(linked ? "" : "pending");
  const [who, setWho] = useState(linked || !me.user ? "" : me.role === "agent" ? "me" : "");
  const [rows, reloadRows] = useLoad<Row[]>(`/bots/${bot.id}/inbox?status=${filter}&assignee=${who}`, 4000);
  const [team] = useLoad<TeamMember[]>(`/bots/${bot.id}/team`, 30000);
  const [contactId, setContactId] = useState<number | null>(linked);
  const nameOf = (id: number | null) => team?.find((t) => t.id === id)?.name;

  return (
    <div className="stack">
      <h1>即時客服</h1>
      <div className="inbox">
        <div className="card conv-list">
          <div className="row" style={{ padding: "8px 8px 0" }}>
            <select value={who} onChange={(e) => setWho(e.target.value)} aria-label="依負責人篩選">
              <option value="">所有負責人</option>
              {me.user && <option value="me">指派給我</option>}
              <option value="none">未指派</option>
              {team?.filter((t) => t.id !== me.user?.id).map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
            </select>
          </div>
          <div className="tabs" role="tablist">
            {FILTERS.map((f) => (
              <button key={f.value} role="tab" aria-selected={filter === f.value} className={filter === f.value ? "active" : ""} onClick={() => setFilter(f.value)}>
                {f.label}
              </button>
            ))}
          </div>
          {rows?.map(({ contact, last_message }) => (
            <div key={contact.id} className={`conv${contact.id === contactId ? " selected" : ""}`} onClick={() => setContactId(contact.id)}>
              <div className="row">
                <strong className="grow">{contact.display_name}</strong>
                <StatusBadge status={contact.inbox_status} />
              </div>
              <div className="muted small">
                {CHANNEL_LABEL[contact.channel] ?? contact.channel} · {messagePreview(last_message.body).slice(0, 40)}
              </div>
              {contact.inbox_status !== "bot" && contact.inbox_status !== "closed" && (
                <div className="small">{contact.assignee_id ? `👤 ${nameOf(contact.assignee_id) ?? "成員"}` : <span className="warn-text">尚未指派</span>}</div>
              )}
            </div>
          ))}
          {rows?.length === 0 && <p className="muted" style={{ padding: 12 }}>沒有對話。</p>}
        </div>
        {contactId ? (
          <Conversation key={contactId} contactId={contactId} team={team || []} onChanged={reloadRows} />
        ) : (
          <div className="card muted" style={{ gridColumn: "span 2" }}>選擇左側的對話。</div>
        )}
      </div>
    </div>
  );
}

function Conversation({ contactId, team, onChanged }: { contactId: number; team: TeamMember[]; onChanged: () => void }) {
  const [contact, reloadContact] = useLoad<Contact>(`/contacts/${contactId}`);
  const [messages, reloadMessages] = useLoad<Message[]>(`/contacts/${contactId}/messages`, 3000);
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const [uncertain, setUncertain] = useState(false);
  const [sending, setSending] = useState(false);
  const sendLock = useRef(false);
  const logRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    logRef.current?.scrollTo(0, logRef.current.scrollHeight);
  }, [messages?.length]);

  if (!contact) return <div className="card muted">載入中…</div>;

  const setStatus = async (status: InboxStatus) => {
    await api(`/contacts/${contactId}/status`, "POST", { status });
    reloadContact();
    reloadMessages();
    onChanged();
  };

  return (
    <>
      <div className="card chat">
        <div className="row" style={{ padding: 10, borderBottom: "1px solid var(--border)" }}>
          <strong className="grow">{contact.display_name}</strong>
          <StatusBadge status={contact.inbox_status} />
          <select
            style={{ width: "auto" }}
            value={contact.assignee_id ?? ""}
            aria-label="負責人"
            onChange={async (e) => {
              try {
                await api(`/contacts/${contactId}/assign`, "POST", { user_id: e.target.value ? Number(e.target.value) : null });
                setError("");
              } catch (err) {
                setError(err instanceof Error ? err.message : String(err));
              }
              reloadContact();
              reloadMessages();
              onChanged();
            }}
          >
            <option value="">未指派</option>
            {team.map((t) => <option key={t.id} value={t.id}>{t.name}{t.on_duty ? "" : "（離線）"}・{t.open}</option>)}
          </select>
          {contact.inbox_status !== "open" && <button className="btn small" onClick={() => setStatus("open")}>接手</button>}
          {contact.inbox_status !== "bot" && <button className="btn small" onClick={() => setStatus("bot")}>交回機器人</button>}
          {contact.inbox_status !== "closed" && <button className="btn small" onClick={() => setStatus("closed")}>結案</button>}
        </div>
        <div className="chat-log" ref={logRef} role="log">
          {messages?.map((m) =>
            m.sender === "system" ? (
              <div key={m.id} className="sys">— {m.body.text} —</div>
            ) : (
              <div key={m.id} className={`bubble ${m.direction === "in" ? "in" : m.sender === "agent" ? "agent" : "out"}`}>
                {m.direction === "out" && <div className="who">{SENDER_LABEL[m.sender] ?? m.sender}{m.agent_name ? ` · ${m.agent_name}` : ""}</div>}
                {m.body.type === "image" ? <img src={m.body.url} alt="" style={{ maxWidth: 200 }} /> : messagePreview(m.body)}
                {!!m.body.buttons?.length && (
                  <div className="row" style={{ marginTop: 6 }}>
                    {m.body.buttons.map((b, i) => <span key={i} className="badge">{b.label}</span>)}
                  </div>
                )}
              </div>
            ),
          )}
        </div>
        <form
          className="chat-form"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!text.trim() || sendLock.current) return;
            sendLock.current = true;
            setSending(true);
            try {
              await api(`/contacts/${contactId}/reply`, "POST", { text });
              setText("");
              setError("");
              setUncertain(false);
              reloadContact();
              reloadMessages();
              onChanged();
            } catch (err) {
              const message = err instanceof Error ? err.message : String(err);
              if (err instanceof ApiError && err.status === 502) {
                setUncertain(true);
                setError(message);
                reloadMessages();
              } else {
                setUncertain(false);
                setError(message);
              }
            } finally {
              sendLock.current = false;
              setSending(false);
            }
          }}
        >
          <input className="grow" placeholder="以真人客服身分回覆（會自動接手對話）" value={text} onChange={(e) => setText(e.target.value)} disabled={sending} />
          <button className="btn primary" disabled={sending}>{sending ? "送出中…" : "送出"}</button>
        </form>
        {uncertain && (
          <p className="error small" role="alert" style={{ padding: "0 10px" }}>
            這則訊息可能已送達，請先確認上方對話紀錄再決定是否重送（輸入框內的文字仍保留）。{error && <><br />{error}</>}
          </p>
        )}
        {!uncertain && error && <p className="error small" style={{ padding: "0 10px" }}>{error}</p>}
      </div>
      <ContactPanel contact={contact} onSaved={reloadContact} />
    </>
  );
}

export function ContactPanel({ contact, onSaved }: { contact: Contact; onSaved: () => void }) {
  const [note, setNote] = useState(contact.note);
  useEffect(() => setNote(contact.note), [contact.id, contact.note]);

  return (
    <div className="card stack panel">
      <h2>{contact.display_name}</h2>
      <div className="muted small">
        {CHANNEL_LABEL[contact.channel] ?? contact.channel} · 加入於 {new Date(contact.created_at).toLocaleDateString()}
      </div>
      <h3>標籤</h3>
      <TagEditor
        contact={contact}
        onChange={async (add, remove) => {
          await api(`/contacts/${contact.id}/tags`, "POST", { add, remove });
          onSaved();
        }}
      />
      <ContactLoyalty contactId={contact.id} />
      <h3>參數</h3>
      {Object.keys(contact.params).length === 0 ? (
        <span className="muted small">尚無資料</span>
      ) : (
        <table>
          <tbody>
            {Object.entries(contact.params).map(([k, v]) => (
              <tr key={k}>
                <th>{k}</th>
                <td>{String(v)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <h3>客服註記</h3>
      <textarea value={note} onChange={(e) => setNote(e.target.value)} />
      <button
        className="btn small"
        disabled={note === contact.note}
        onClick={async () => {
          await api(`/contacts/${contact.id}`, "PATCH", { note });
          onSaved();
        }}
      >
        儲存註記
      </button>
    </div>
  );
}
