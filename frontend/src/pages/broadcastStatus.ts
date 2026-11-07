import type { Broadcast } from "../api";

const LABELS: Record<string, string> = {
  draft: "草稿",
  scheduled: "已排程",
  sending: "傳送中",
  sent: "已送出",
  partial: "部分送達",
  cancelled: "已取消",
  failed: "失敗",
};

// An unknown status is shown as it is: calling it "failed" would make people resend a broadcast that may have gone out.
export function broadcastStatusLabel(status: string): string {
  return LABELS[status] ?? status;
}

// partial and failed both need a person to look at them (and neither may be resent blindly), so both are shown as errors.
export function broadcastNeedsAttention(status: string): boolean {
  return status === "failed" || status === "partial";
}

// The text shown right after pressing send. Never reports a non-sent result as "LINE failed": the cause may be Messenger,
// and for partial/failed some people may already have the message, so it always warns against resending.
export function broadcastResult(b: Pick<Broadcast, "status" | "sent_count" | "error">): { text: string; alert: boolean } {
  const detail = b.error ? `\n${b.error}` : "";
  if (b.status === "sent") return { text: `已送出 ${b.sent_count} 人${detail}`, alert: false };
  if (b.status === "partial") {
    return { text: `部分送達：${b.sent_count} 人已收到，其餘人未送達或結果不明。可能已有人收到，請不要直接重送。${detail}`, alert: true };
  }
  if (b.status === "failed") {
    return { text: `推播失敗：${b.sent_count} 人確定收到。可能已有人收到，請不要直接重送。${detail}`, alert: true };
  }
  return { text: `${broadcastStatusLabel(b.status)}${detail}`, alert: false };
}

// The request itself failed (500, proxy timeout, connection lost, or a rejected input). The server may have sent the
// broadcast before failing (and an immediate send is committed only afterwards, so the history may not show it yet), so the
// original message is followed by a warning; it is shown for input errors too on purpose.
export function broadcastRequestError(message: string): string {
  return `${message}\n如果不是輸入有誤，訊息可能已經送出、已有人收到。推播紀錄可能稍後才會出現，現在查不到不代表沒送出。請稍後重新整理頁面，再查看下方推播紀錄；重新整理後這則警告會消失，請先記下。請不要直接重送。`;
}

// When it was sent or, if it has not been sent yet, when it is due.
export function broadcastTime(b: Pick<Broadcast, "sent_at" | "scheduled_at">): string {
  return b.sent_at ?? b.scheduled_at ?? "";
}
