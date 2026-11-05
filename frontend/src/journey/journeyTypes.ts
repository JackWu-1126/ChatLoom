// Journey node kinds understood by backend/app/journeys.py. Handle ids must match its _next() lookups.
import { Condition, JourneyStats } from "../api";

export type JourneyData = {
  event?: string;
  tag?: string;
  campaign_id?: number;
  link_id?: number;
  rules?: Condition[];
  mode?: "duration" | "time_of_day" | "until";
  amount?: number;
  unit?: "minutes" | "hours" | "days";
  time?: string;
  until?: string;
  text?: string;
  image_url?: string;
  buttons?: { label: string; url: string }[];
  flow_id?: number;
  branches?: { label: string; weight: number }[];
  add?: string[];
  remove?: string[];
  /** Display only: stats injected by the editor, stripped before saving. */
  __stats?: JourneyStats["nodes"][string];
};

export const JKINDS: Record<string, { label: string; icon: string; defaults: JourneyData }> = {
  trigger: { label: "觸發事件", icon: "⚡", defaults: { event: "follow" } },
  condition: { label: "檢查條件", icon: "🔀", defaults: { rules: [{ kind: "tag", op: "has", tag: "" }] } },
  wait: { label: "等待時間", icon: "⏳", defaults: { mode: "duration", amount: 1, unit: "days" } },
  send: { label: "推送訊息", icon: "✉️", defaults: { text: "", buttons: [] } },
  split: { label: "A/B 分流", icon: "🧪", defaults: { branches: [{ label: "A", weight: 50 }, { label: "B", weight: 50 }] } },
  tag: { label: "貼標籤", icon: "🏷️", defaults: { add: [], remove: [] } },
};

export const JADDABLE = ["condition", "wait", "send", "split", "tag"];

export const TRIGGER_LABEL: Record<string, string> = {
  follow: "加入好友／開啟 WebChat",
  tag_added: "被貼上標籤",
  campaign: "參加行銷活動",
  link_join: "從導流連結加入",
  manual: "手動加入（依受眾條件）",
};

const UNIT_LABEL = { minutes: "分鐘", hours: "小時", days: "天" };

export function jOutHandles(kind: string, data: JourneyData): { id: string; label: string }[] {
  switch (kind) {
    case "condition":
      return [{ id: "yes", label: "符合" }, { id: "no", label: "不符合" }];
    case "split":
      return (data.branches || []).map((b, i) => ({ id: `branch-${i}`, label: `${b.label || `分支 ${i + 1}`}（${b.weight}）` }));
    default:
      return [{ id: "next", label: "下一步" }];
  }
}

export function describeCondition(c: Condition): string {
  if (c.kind === "tag") return `${c.op === "not_has" ? "沒有" : "有"}標籤「${c.tag || "?"}」`;
  if (c.kind === "channel") return `渠道是 ${({ line: "LINE", webchat: "WebChat", messenger: "Messenger", instagram: "Instagram" } as Record<string, string>)[c.value || ""] ?? "?"}`;
  return `${c.key || "?"} ${c.op === "exists" ? "已填寫" : c.op === "contains" ? `包含 ${c.value}` : `= ${c.value}`}`;
}

export function jSummary(kind: string, data: JourneyData): string {
  switch (kind) {
    case "trigger":
      return TRIGGER_LABEL[data.event || ""] + (data.event === "tag_added" && data.tag ? `「${data.tag}」` : "");
    case "condition":
      return (data.rules || []).map(describeCondition).join("\n且 ") || "（未設定）";
    case "wait":
      if (data.mode === "time_of_day") return `等到下一個 ${data.time || "09:00"}`;
      if (data.mode === "until") return data.until ? `等到 ${new Date(data.until).toLocaleString()}` : "（未設定日期）";
      return `等待 ${data.amount ?? 0} ${UNIT_LABEL[data.unit || "hours"]}`;
    case "send":
      if (data.flow_id) return `執行腳本 #${data.flow_id}`;
      return [data.image_url ? "🖼 圖片" : "", data.text || "", ...(data.buttons || []).map((b) => `🔗 ${b.label}`)].filter(Boolean).join("\n") || "（空白訊息）";
    case "tag":
      return [data.add?.length ? `＋ ${data.add.join("、")}` : "", data.remove?.length ? `－ ${data.remove.join("、")}` : ""].filter(Boolean).join("\n") || "（未設定）";
    case "split":
      return "沒接下一步的分支＝控制組";
    default:
      return "";
  }
}
