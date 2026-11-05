import type { Broadcast } from "../api";

const LABELS: Record<string, string> = {
  draft: "草稿",
  scheduled: "已排程",
  sending: "傳送中",
  sent: "已送出",
  cancelled: "已取消",
  failed: "失敗",
};

// An unknown status is shown as it is: calling it "failed" would make people resend a broadcast that may have gone out.
export function broadcastStatusLabel(status: string): string {
  return LABELS[status] ?? status;
}

// When it was sent or, if it has not been sent yet, when it is due.
export function broadcastTime(b: Pick<Broadcast, "sent_at" | "scheduled_at">): string {
  return b.sent_at ?? b.scheduled_at ?? "";
}
