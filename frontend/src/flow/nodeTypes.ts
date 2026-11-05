// Node kinds understood by backend/app/engine.py. Handle ids must match the engine's edge lookup.

export interface ButtonDef {
  label: string;
  url?: string;
  add_tags?: string[];
}

export interface RuleDef {
  kind: "tag" | "param";
  tag?: string;
  key?: string;
  op: string;
  value?: string;
}

export type NodeData = {
  text?: string;
  image_url?: string;
  buttons?: ButtonDef[];
  prompt?: string;
  param?: string;
  validate?: string;
  error_text?: string;
  add?: string[];
  remove?: string[];
  key?: string;
  value?: string;
  rules?: RuleDef[];
  branches?: { weight: number }[];
  flow_id?: number;
  instructions?: string;
  campaign_id?: number;
  button_label?: string;
};

export const KINDS: Record<string, { label: string; defaults: NodeData }> = {
  start: { label: "開始", defaults: {} },
  message: { label: "訊息", defaults: { text: "", buttons: [] } },
  input: { label: "提問", defaults: { prompt: "請輸入您的姓名", param: "name", validate: "any" } },
  tag: { label: "貼標籤", defaults: { add: [], remove: [] } },
  set_param: { label: "設定參數", defaults: { key: "", value: "" } },
  condition: { label: "條件分流", defaults: { rules: [{ kind: "tag", tag: "", op: "has" }] } },
  random: { label: "隨機分流", defaults: { branches: [{ weight: 1 }, { weight: 1 }] } },
  handoff: { label: "轉真人客服", defaults: { text: "已為您轉接專人，請稍候。" } },
  goto_flow: { label: "跳到其他腳本", defaults: {} },
  ai: { label: "AI 回答", defaults: { text: "請直接輸入您的問題，我來為您解答。", instructions: "" } },
  campaign: { label: "行銷活動", defaults: { text: "", button_label: "立即參加" } },
};

export const ADDABLE = ["message", "input", "tag", "set_param", "condition", "random", "ai", "campaign", "handoff", "goto_flow"];

export function outHandles(kind: string, data: NodeData): { id: string; label: string }[] {
  switch (kind) {
    case "start":
    case "campaign":
    case "input":
    case "tag":
    case "set_param":
      return [{ id: "next", label: "下一步" }];
    case "message": {
      const replies = (data.buttons || []).map((b, i) => ({ b, i })).filter(({ b }) => !b.url);
      if (replies.length) return replies.map(({ b, i }) => ({ id: `btn-${i}`, label: b.label || `按鈕 ${i + 1}` }));
      return [{ id: "next", label: "下一步" }];
    }
    case "condition":
      return [
        ...(data.rules || []).map((r, i) => ({ id: `rule-${i}`, label: describeRule(r) })),
        { id: "else", label: "其他" },
      ];
    case "random":
      return (data.branches || []).map((b, i) => ({ id: `branch-${i}`, label: `分支 ${i + 1}（權重 ${b.weight}）` }));
    case "ai":
      return [{ id: "handoff", label: "AI 無法處理時" }];
    default:
      return [];
  }
}

export function describeRule(r: RuleDef): string {
  if (r.kind === "tag") return `${r.op === "has" ? "有" : "沒有"}標籤「${r.tag || "?"}」`;
  const ops: Record<string, string> = { eq: "=", neq: "≠", contains: "包含", exists: "已填", not_exists: "未填" };
  return `${r.key || "?"} ${ops[r.op] || r.op} ${["exists", "not_exists"].includes(r.op) ? "" : r.value || ""}`.trim();
}

export function summary(kind: string, data: NodeData): string {
  switch (kind) {
    case "message":
      return [data.image_url ? "🖼 圖片" : "", data.text || ""].filter(Boolean).join("\n") || "（空白訊息）";
    case "input":
      return `${data.prompt || ""}\n→ 存到 ${data.param || "?"}`;
    case "tag":
      return [
        data.add?.length ? `＋ ${data.add.join("、")}` : "",
        data.remove?.length ? `－ ${data.remove.join("、")}` : "",
      ]
        .filter(Boolean)
        .join("\n") || "（未設定）";
    case "set_param":
      return `${data.key || "?"} = ${data.value || ""}`;
    case "handoff":
      return data.text || "";
    case "ai":
      return [data.text || "", data.instructions ? `指示：${data.instructions}` : ""].filter(Boolean).join("\n") || "AI 依知識庫回答";
    case "goto_flow":
      return data.flow_id ? `腳本 #${data.flow_id}` : "（未選擇）";
    case "campaign":
      return data.campaign_id ? [`活動 #${data.campaign_id}`, data.text || ""].filter(Boolean).join("\n") : "（未選擇活動）";
    default:
      return "";
  }
}
