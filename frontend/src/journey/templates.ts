import { Graph } from "../api";
import { JourneyData } from "./journeyTypes";

type N = [id: string, type: string, x: number, y: number, data: JourneyData];
type E = [source: string, target: string, handle?: string];

function graph(nodes: N[], edges: E[]): Graph {
  return {
    nodes: nodes.map(([id, type, x, y, data]) => ({ id, type, position: { x, y }, data })),
    edges: edges.map(([source, target, handle = "next"]) => ({ id: `e-${source}-${handle}-${target}`, source, sourceHandle: handle, target })),
  };
}

export interface JourneyTemplate {
  id: string;
  name: string;
  desc: string;
  goal_tag?: string;
  graph: Graph;
}

export const TEMPLATES: JourneyTemplate[] = [
  {
    id: "blank",
    name: "空白旅程",
    desc: "從一個觸發節點開始自己設計",
    graph: graph([["trigger", "trigger", 40, 120, { event: "follow" }]], []),
  },
  {
    id: "welcome",
    name: "新好友歡迎序列",
    desc: "加好友立即歡迎，隔天沒購買的人再送首購優惠",
    goal_tag: "已購買",
    graph: graph(
      [
        ["trigger", "trigger", 40, 140, { event: "follow" }],
        ["hello", "send", 320, 120, { text: "嗨 {{name}}，謝謝你加入！這裡會不定期分享新品與優惠 ✨", buttons: [{ label: "逛逛新品", url: "https://" }] }],
        ["wait", "wait", 620, 140, { mode: "duration", amount: 1, unit: "days" }],
        ["check", "condition", 900, 140, { rules: [{ kind: "tag", op: "not_has", tag: "已購買" }] }],
        ["coupon", "send", 1180, 100, { text: "送你一張首購 9 折券，結帳輸入 WELCOME10 即可使用！" }],
      ],
      [["trigger", "hello"], ["hello", "wait"], ["wait", "check"], ["check", "coupon", "yes"]],
    ),
  },
  {
    id: "campaign-followup",
    name: "活動參加後追蹤",
    desc: "參加活動的隔天早上 10 點送感謝訊息與下一步",
    graph: graph(
      [
        ["trigger", "trigger", 40, 140, { event: "campaign" }],
        ["wait", "wait", 320, 140, { mode: "time_of_day", time: "10:00" }],
        ["thanks", "send", 600, 120, { text: "謝謝你參加活動！還有更多會員好禮等你 👉", buttons: [{ label: "看會員好禮", url: "https://" }] }],
      ],
      [["trigger", "wait"], ["wait", "thanks"]],
    ),
  },
  {
    id: "interest",
    name: "興趣標籤推薦",
    desc: "被貼上興趣標籤一小時後，推薦相關商品並貼上已推薦",
    graph: graph(
      [
        ["trigger", "trigger", 40, 140, { event: "tag_added", tag: "興趣-保養" }],
        ["wait", "wait", 320, 140, { mode: "duration", amount: 1, unit: "hours" }],
        ["rec", "send", 600, 120, { text: "看你對保養有興趣，這幾款本月最受歡迎 💧", buttons: [{ label: "看推薦", url: "https://" }] }],
        ["tag", "tag", 900, 140, { add: ["已推薦-保養"] }],
      ],
      [["trigger", "wait"], ["wait", "rec"], ["rec", "tag"]],
    ),
  },
  {
    id: "ab",
    name: "A/B 推播測試",
    desc: "手動挑選受眾，兩種文案各半，另留控制組比較轉換",
    goal_tag: "已購買",
    graph: graph(
      [
        ["trigger", "trigger", 40, 160, { event: "manual" }],
        ["split", "split", 320, 140, { branches: [{ label: "A 文案", weight: 45 }, { label: "B 文案", weight: 45 }, { label: "控制組", weight: 10 }] }],
        ["a", "send", 640, 40, { text: "【限時】全館 9 折，只到週日！", buttons: [{ label: "立即選購", url: "https://" }] }],
        ["b", "send", 640, 240, { text: "【限時】滿千送百，只到週日！", buttons: [{ label: "立即選購", url: "https://" }] }],
      ],
      [["trigger", "split"], ["split", "a", "branch-0"], ["split", "b", "branch-1"]],
    ),
  },
  {
    id: "link",
    name: "導流來源歡迎",
    desc: "從 QR／短網址加入的人，依來源送專屬訊息",
    graph: graph(
      [
        ["trigger", "trigger", 40, 140, { event: "link_join" }],
        ["check", "condition", 320, 140, { rules: [{ kind: "param", op: "contains", key: "source", value: "門市" }] }],
        ["store", "send", 620, 60, { text: "歡迎從門市來！出示這則訊息享現場 95 折。" }],
        ["online", "send", 620, 240, { text: "歡迎加入！線上首購輸入 HELLO 折 50 元。" }],
      ],
      [["trigger", "check"], ["check", "store", "yes"], ["check", "online", "no"]],
    ),
  },
];
