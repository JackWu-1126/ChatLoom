import { useState } from "react";
import { Contact, InboxStatus, MessageBody, Tag } from "./api";

const TAG_CLASS: Record<string, string> = { ai: "tag ai", purchase: "tag purchase" };

export function TagChip({ tag, onRemove }: { tag: Tag; onRemove?: () => void }) {
  return (
    <span className={TAG_CLASS[tag.source] || "tag"}>
      {tag.name}
      {onRemove && (
        <button aria-label={`移除 ${tag.name}`} onClick={onRemove}>
          ×
        </button>
      )}
    </span>
  );
}

export function TagEditor({ contact, onChange }: { contact: Contact; onChange: (add: string[], remove: string[]) => void }) {
  const [value, setValue] = useState("");
  return (
    <div className="stack">
      <div className="row">
        {contact.tags.map((t) => (
          <TagChip key={t.id} tag={t} onRemove={() => onChange([], [t.name])} />
        ))}
        {contact.tags.length === 0 && <span className="muted small">沒有標籤</span>}
      </div>
      <form
        className="row"
        onSubmit={(e) => {
          e.preventDefault();
          if (value.trim()) onChange([value.trim()], []);
          setValue("");
        }}
      >
        <input className="grow" placeholder="新增標籤" value={value} onChange={(e) => setValue(e.target.value)} />
        <button className="btn small">加入</button>
      </form>
    </div>
  );
}

export const STATUS_LABEL: Record<InboxStatus, string> = {
  bot: "機器人",
  pending: "等待中",
  open: "處理中",
  closed: "已結案",
};

export function StatusBadge({ status }: { status: InboxStatus }) {
  return <span className={`badge ${status}`}>{STATUS_LABEL[status]}</span>;
}

export const CHANNEL_LABEL: Record<string, string> = { line: "LINE", webchat: "WebChat", messenger: "Messenger", instagram: "Instagram" };

export function messagePreview(body: MessageBody): string {
  if (body.type === "image") return "🖼 圖片";
  if (body.type === "postback") return body.text ? `點擊「${body.text}」` : "點擊按鈕";
  return body.text || "";
}
