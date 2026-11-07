import type { Broadcast } from "../api";

const LABELS: Record<string, string> = {
  draft: "草稿",
  scheduled: "已排程",
  sending: "傳送中",
  sent: "已送出",
  partial: "部分送達",
  interrupted: "中斷，可能部分送達",
  missed: "已錯過",
  cancelled: "已取消",
  failed: "失敗",
};

// An unknown status is shown as it is: calling it "failed" would make people resend a broadcast that may have gone out.
export function broadcastStatusLabel(status: string): string {
  return LABELS[status] ?? status;
}

// partial, failed and interrupted all need a person to look at them (and none may be resent blindly), so all are shown as errors.
// missed was NOT sent (its time passed by more than the limit before the scheduler got to it), so nobody is harmed, but the
// message the operator planned never went out and nothing will send it later: it needs a decision, so it is red as well.
export function broadcastNeedsAttention(status: string): boolean {
  return status === "failed" || status === "partial" || status === "interrupted" || status === "missed";
}

export const MISSED_HINT = "「已錯過」的推播沒有送出，也不會自動補送、不能取消；需要的話請重新建立。";

// The server refuses a broadcast to nobody and writes no record (HTTP 422). api() keeps only the message, so it is recognised by
// its first words (the same text as NO_AUDIENCE_DETAIL in backend/app/broadcasts.py; a smoke test goes through the real server).
const NO_AUDIENCE_PREFIX = "受眾是 0 人";
export function isNoAudienceError(message: string): boolean {
  return message.startsWith(NO_AUDIENCE_PREFIX);
}

// Shown instead of the generic request-failure warning: nothing was sent and no record exists, so there is nothing to look up.
export function broadcastNoAudienceText(message: string): string {
  return `沒有推播：${message}`;
}

export const NO_AUDIENCE_HINT = "目前的篩選結果是 0 人，沒有人可以推播。請調整左邊的條件。";

// The people column. While a send runs the number is still growing, and after an interruption it is only the people known
// to have received it (the batch in flight may have arrived too): never a bare number that reads as "this many, no more".
export function broadcastCount(b: Pick<Broadcast, "status" | "sent_count">): string {
  if (b.status === "interrupted") return `至少 ${b.sent_count}（實際人數不明）`;
  if (b.status === "sending") return `${b.sent_count}（傳送中，會增加）`;
  return String(b.sent_count);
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
  if (b.status === "interrupted") {
    return { text: `傳送中斷：至少 ${b.sent_count} 人確定收到，實際人數不明，可能已有更多人收到。請不要直接重送。${detail}`, alert: true };
  }
  return { text: `${broadcastStatusLabel(b.status)}${detail}`, alert: false };
}

// The request itself failed (500, proxy timeout, connection lost, or a rejected input). The server writes the record before it
// sends anything, so after a reload the history shows what really happened: no record = it failed before sending; "sending" =
// still going, or the sending process died and the row turns "interrupted" a few minutes later. Neither means nothing was
// sent. The warning is shown for input errors too on purpose.
export function broadcastRequestError(message: string): string {
  return `${message}\n如果不是輸入有誤，推播可能已經開始傳送、已有人收到。紀錄會在傳送前先寫入，請稍後重新整理頁面，再查看下方推播紀錄；重新整理後這則警告會消失，請先記下。看到「傳送中」代表還在送，或傳送程式已中斷，幾分鐘後會變成「中斷，可能部分送達」，兩者都不代表沒送出。查不到紀錄，代表傳送前就失敗，沒有送出。請不要直接重送。`;
}

// When it was sent or, if it has not been sent yet, when it is due. A send that is running or was interrupted shows its last
// progress instead: that is when it was last known to be alive.
export function broadcastTime(b: Pick<Broadcast, "status" | "sent_at" | "scheduled_at" | "progress_at">): string {
  if (!b.sent_at && (b.status === "sending" || b.status === "interrupted") && b.progress_at) return b.progress_at;
  return b.sent_at ?? b.scheduled_at ?? "";
}
