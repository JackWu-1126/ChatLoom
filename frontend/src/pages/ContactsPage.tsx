import { useState } from "react";
import { api, Contact, Tag } from "../api";
import { useBot } from "../App";
import { CHANNEL_LABEL, StatusBadge, TagChip } from "../components";
import { useLoad } from "../useLoad";
import { ContactPanel } from "./InboxPage";

export default function ContactsPage() {
  const { bot } = useBot();
  const [q, setQ] = useState("");
  const [tag, setTag] = useState("");
  const query = new URLSearchParams({ q, tag }).toString();
  const [contacts, reloadContacts] = useLoad<Contact[]>(`/bots/${bot.id}/contacts?${query}`);
  const [tags, reloadTags] = useLoad<Tag[]>(`/bots/${bot.id}/tags`);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [newTag, setNewTag] = useState("");
  const selected = contacts?.find((c) => c.id === selectedId);

  return (
    <div className="stack">
      <h1>受眾與標籤</h1>
      <div className="card stack">
        <h2>標籤</h2>
        <p className="muted small">灰色＝規則標籤（腳本、按鈕、手動），紫色＝AI 標籤，橘色＝購買紀錄。點標籤可篩選用戶。</p>
        <div className="row">
          {tags?.map((t) => (
            <span key={t.id} style={{ cursor: "pointer", opacity: tag && tag !== t.name ? 0.5 : 1 }} onClick={() => setTag(tag === t.name ? "" : t.name)}>
              <TagChip tag={{ ...t, name: `${t.name} (${t.count})` }} />
            </span>
          ))}
          <form
            className="row"
            onSubmit={async (e) => {
              e.preventDefault();
              await api(`/bots/${bot.id}/tags`, "POST", { name: newTag });
              setNewTag("");
              reloadTags();
            }}
          >
            <input style={{ width: 140 }} placeholder="新標籤" value={newTag} onChange={(e) => setNewTag(e.target.value)} required />
            <button className="btn small">建立</button>
          </form>
        </div>
      </div>
      <div className="row">
        <input className="grow" placeholder="搜尋名稱或 ID" value={q} onChange={(e) => setQ(e.target.value)} />
        {tag && <button className="btn" onClick={() => setTag("")}>清除標籤篩選「{tag}」</button>}
      </div>
      <div className="grid-2" style={{ gridTemplateColumns: selected ? "2fr 1fr" : "1fr" }}>
        <div className="card" style={{ overflowX: "auto" }}>
          <table>
            <thead>
              <tr>
                <th>名稱</th>
                <th>渠道</th>
                <th>標籤</th>
                <th>狀態</th>
                <th>最近互動</th>
              </tr>
            </thead>
            <tbody>
              {contacts?.map((c) => (
                <tr key={c.id} className="clickable" onClick={() => setSelectedId(c.id)}>
                  <td>{c.display_name}</td>
                  <td>{CHANNEL_LABEL[c.channel] ?? c.channel}</td>
                  <td>
                    <div className="row">{c.tags.map((t) => <TagChip key={t.id} tag={t} />)}</div>
                  </td>
                  <td><StatusBadge status={c.inbox_status} /></td>
                  <td className="muted">{new Date(c.last_seen_at).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {contacts?.length === 0 && <p className="muted">沒有符合的用戶。</p>}
        </div>
        {selected && (
          <ContactPanel
            contact={selected}
            onSaved={() => {
              reloadContacts();
              reloadTags();
            }}
          />
        )}
      </div>
    </div>
  );
}
