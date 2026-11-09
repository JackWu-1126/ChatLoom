/** A signed-in user's session token, or the system key (CHATLOOM_ADMIN_TOKEN). */
export interface Credential {
  kind: "session" | "system";
  token: string;
}

const AUTH_KEY = "chatloom-auth";
const LEGACY_KEY = "chatloom-admin-token"; // before user accounts, the dashboard stored the system key here

function loadCredential(): Credential | null {
  try {
    const raw = localStorage.getItem(AUTH_KEY);
    if (raw) return JSON.parse(raw) as Credential;
    const legacy = localStorage.getItem(LEGACY_KEY);
    return legacy ? { kind: "system", token: legacy } : null;
  } catch {
    return null;
  }
}

let credential = loadCredential();

export function setCredential(next: Credential | null): void {
  credential = next;
  try {
    localStorage.removeItem(LEGACY_KEY);
    if (next) localStorage.setItem(AUTH_KEY, JSON.stringify(next));
    else localStorage.removeItem(AUTH_KEY);
  } catch {
    /* storage blocked: the credential lives only for this page load */
  }
}

export function authHeaders(): Record<string, string> {
  if (!credential) return {};
  return credential.kind === "session" ? { Authorization: `Bearer ${credential.token}` } : { "X-Admin-Token": credential.token };
}

export class AuthError extends Error {}

/** FastAPI's detail is a string (HTTPException) or an array of {loc, msg} (request validation); both become readable text. */
export function detailText(detail: unknown): string | null {
  if (typeof detail === "string") return detail;
  if (!Array.isArray(detail) || detail.length === 0) return null;
  const parts = detail.map((d) => {
    if (typeof d === "string") return d;
    const msg = d && typeof d.msg === "string" ? d.msg : JSON.stringify(d);
    const loc = d && Array.isArray(d.loc) ? d.loc.filter((x: unknown) => x !== "body" && x !== "query").join(".") : "";
    return loc ? `${loc}：${msg}` : msg;
  });
  return parts.join("\n");
}

/** An answer from the server that was not ok. `status` is the HTTP status; a failure with no answer at all (lost connection) is not an ApiError. */
export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

async function failure(r: Response): Promise<Error> {
  const detail = await r.json().catch(() => ({}));
  return new ApiError(detailText(detail.detail) ?? `${r.status} ${r.statusText}`, r.status);
}

/** Login, setup and status live outside /api/admin and don't need a credential. */
export async function authApi<T>(path: string, method = "GET", body?: unknown, headers: Record<string, string> = {}): Promise<T> {
  const r = await fetch(`/api/auth${path}`, {
    method,
    headers: { "Content-Type": "application/json", ...headers },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!r.ok) throw await failure(r);
  return r.json();
}

export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const r = await fetch(`/api/admin${path}`, {
    method,
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (r.status === 401) throw new AuthError("登入已失效，請重新登入");
  if (!r.ok) throw await failure(r);
  return r.json();
}

export type Role = "admin" | "marketer" | "agent";

export interface User {
  id: number;
  email: string;
  name: string;
  role: Role;
  role_label: string;
  active: boolean;
  bot_ids: number[];
  created_at: string;
  last_login_at: string | null;
}

export interface Me {
  user: User | null; // null = system key
  role: Role;
  role_label: string;
}

export interface Bot {
  id: number;
  name: string;
  line_channel_secret_set: boolean;
  line_access_token_set: boolean;
  welcome_flow_id: number | null;
  fallback_flow_id: number | null;
  line_basic_id: string;
  meta_page_token_set: boolean;
  meta_app_secret_set: boolean;
  meta_verify_token: string;
  meta_webhook_url: string;
  line_webhook_url: string;
  webchat_snippet: string;
}

export interface FlowNodeData {
  [key: string]: unknown;
}

export interface Graph {
  nodes: { id: string; type: string; position: { x: number; y: number }; data: FlowNodeData; deletable?: boolean }[];
  edges: { id: string; source: string; sourceHandle?: string | null; target: string }[];
}

export interface FlowSummary {
  id: number;
  bot_id: number;
  name: string;
  updated_at: string;
}

export interface Flow extends FlowSummary {
  graph: Graph;
}

export interface Trigger {
  id: number;
  keywords: string[];
  match: "exact" | "contains";
  flow_id: number;
}

export interface Tag {
  id: number;
  name: string;
  source: string;
  count?: number;
}

export type InboxStatus = "bot" | "pending" | "open" | "closed";

export interface Contact {
  id: number;
  channel: string;
  external_id: string;
  display_name: string;
  params: Record<string, string>;
  tags: Tag[];
  inbox_status: InboxStatus;
  assignee_id: number | null;
  note: string;
  created_at: string;
  last_seen_at: string;
}

export interface MessageBody {
  type: string;
  text?: string;
  url?: string;
  payload?: string;
  buttons?: { label: string; payload?: string; url?: string }[];
}

export interface Message {
  id: number;
  direction: "in" | "out";
  sender: string;
  agent_name?: string;
  body: MessageBody;
  created_at: string;
}

export interface Condition {
  kind: "tag" | "channel" | "param";
  tag?: string;
  op?: string;
  value?: string;
  key?: string;
}

export interface Broadcast {
  id: number;
  name: string;
  conditions: Condition[];
  message: { outs: MessageBody[] };
  status: string;
  sent_count: number;
  error: string;
  created_at: string;
  sent_at: string | null;
  scheduled_at?: string; // only present on broadcasts created with a schedule
  progress_at?: string | null; // last sign of life of a send (set when it starts, moves after every batch)
}

export interface AiConfig {
  enabled: boolean;
  api_key_set: boolean;
  env_key_set: boolean;
  model: string;
  default_model: string;
  persona: string;
  unknown_text: string;
  handoff_text: string;
  max_misses: number;
  auto_tag: boolean;
  tag_candidates: string[];
}

export interface KnowledgeItem {
  id: number;
  kind: "faq" | "doc";
  title: string;
  content: string;
  verbatim: boolean;
  enabled: boolean;
  updated_at: string;
}

export type AiOutcome = "answered" | "verbatim" | "unknown" | "handoff" | "error";

export interface AiResult {
  outcome: AiOutcome;
  reply: string;
  used_ids: number[];
  tags: string[];
  passages: { item_id: number; kind: string; title: string; text: string; score: number }[];
  error: string;
  input_tokens: number;
  output_tokens: number;
}

export interface AiStats {
  total: number;
  outcomes: Record<AiOutcome, number>;
  resolved_rate: number;
  handoff_rate: number;
  tokens: { input: number; output: number };
  daily: { date: string; total: number; resolved: number; unknown: number; handoff: number }[];
  unanswered: { id: number; contact_id: number | null; question: string; outcome: AiOutcome; error: string; created_at: string }[];
  top_items: { id: number; title: string; kind: string; count: number }[];
  top_tags: { name: string; count: number }[];
}

export interface AiInsights {
  summary: string;
  themes: { name: string; count: number; examples: string[] }[];
  gaps: { question: string; suggestion: string }[];
  question_count: number;
}

export type CampaignKind = "survey" | "wheel" | "scratch" | "stamp" | "checkin" | "redeem" | "referral";
export type PrizeKind = "text" | "code" | "points" | "none";

export interface Prize {
  id: number;
  name: string;
  kind: PrizeKind;
  message: string;
  weight: number;
  quantity: number | null;
  awarded: number;
  cost: number;
  code_pool_id: number | null;
  points: number;
  points_campaign_id: number | null;
  codes_left?: number;
}

export interface SurveyQuestion {
  id: string;
  title: string;
  type: "text" | "choice" | "email" | "phone" | "number";
  options?: { label: string; tags?: string[] }[];
  param?: string;
}

export interface CampaignSettings {
  intro?: string;
  color?: string;
  questions?: SurveyQuestion[];
  once?: boolean;
  thanks?: string;
  prize_id?: number | null;
  plays_total?: number;
  plays_per_day?: number;
  claim_keys?: { key: string; points: number; label: string }[];
  stamp_campaign_id?: number | null;
  points_per_day?: number;
  streak_days?: number;
  streak_prize_id?: number | null;
  code_pool_id?: number | null;
  max_invites?: number;
  inviter_prize_id?: number | null;
  invitee_prize_id?: number | null;
  webchat_url?: string;
}

export interface CampaignSummary {
  id: number;
  bot_id: number;
  kind: CampaignKind;
  kind_label: string;
  name: string;
  active: boolean;
  starts_at: string | null;
  ends_at: string | null;
  closed_reason: string;
  created_at: string;
  participants: number;
}

export interface Campaign extends CampaignSummary {
  settings: CampaignSettings;
  prizes: Prize[];
  claim_links?: { key: string; points: number; label: string; text: string; line_link: string }[];
}

export interface CodePool {
  id: number;
  name: string;
  total: number;
  used: number;
  created_at: string;
}

export interface RewardRow {
  id: number;
  campaign_id: number;
  contact_id: number;
  contact_name?: string;
  name: string;
  kind: PrizeKind;
  code: string;
  created_at: string;
  redeemed_at: string | null;
}

export interface CampaignReport {
  entries: number;
  participants: number;
  by_kind: { kind: string; label: string; count: number }[];
  daily: { date: string; entries: number; participants: number }[];
  prizes: Prize[];
  rewards: number;
  redeemed: number;
  questions?: { id: string; title: string; type: string; answered: number; options: { label: string; count: number }[] }[];
  points?: { issued: number; spent: number; holders: number };
  top_inviters?: { contact_id: number; name: string; count: number }[];
}

/** Download an admin endpoint as a file (the token header rules out a plain link). */
export async function download(path: string, filename: string): Promise<void> {
  const r = await fetch(`/api/admin${path}`, { headers: authHeaders() });
  if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export type JourneyTrigger = "follow" | "tag_added" | "campaign" | "link_join" | "manual";

export interface JourneySummary {
  id: number;
  bot_id: number;
  name: string;
  active: boolean;
  allow_reentry: boolean;
  goal_tag: string;
  trigger: JourneyTrigger | "";
  trigger_label: string;
  updated_at: string;
  runs: number;
  active_runs: number;
  converted: number;
}

export interface Journey extends JourneySummary {
  graph: Graph;
}

export interface JourneyStats {
  runs: number;
  active: number;
  done: number;
  exited: number;
  converted: number;
  nodes: Record<string, Partial<Record<"enter" | "wait" | "waiting" | "send" | "fail" | "click" | "convert" | "done" | "exit", number>>>;
  splits: { node_id: string; branches: { label: string; control: boolean; entered: number; clicked: number; converted: number }[] }[];
}

export interface TrackLink {
  id: number;
  code: string;
  name: string;
  channel: "line" | "webchat";
  message: string;
  webchat_url: string;
  tags: string[];
  params: Record<string, string>;
  flow_id: number | null;
  short_url: string;
  destination: string;
  line_text: string;
  opens: number;
  joins: number;
  new_contacts: number;
  created_at: string;
}

export interface Analytics {
  total: number;
  reachable: number;
  new: number;
  active: number;
  blocked: number;
  engagement_rate: number;
  by_channel: Record<string, number>;
  sources: { name: string; count: number }[];
  daily: { date: string; new: number; active: number; inbound: number; outbound: number }[];
}

export interface Hotspot {
  flow_id: number;
  flow_name: string;
  node_id: string;
  text: string;
  shown: number;
  clicks: number;
  click_rate: number;
  dropped: number;
  buttons: { label: string; clicks: number }[];
}

export interface ServiceReport {
  handoffs: number;
  by_source: Record<string, number>;
  replied: number;
  unreplied: number;
  closed: number;
  avg_first_reply_min: number | null;
  median_first_reply_min: number | null;
  agent_messages: number;
  waiting_now: number;
}

export interface TeamMember {
  id: number;
  name: string;
  role: Role;
  role_label: string;
  on_duty: boolean;
  available: boolean;
  open: number;
}

export interface AssignConfig {
  mode: "manual" | "round_robin" | "least_busy";
  max_open: number;
  only_on_duty: boolean;
}

export interface Availability {
  available: boolean;
  schedule: { days: number[]; start: string; end: string } | null;
  on_duty: boolean;
}

export interface AgentReport {
  agents: {
    user_id: number;
    name: string;
    role_label: string;
    on_duty: boolean;
    assigned: number;
    closed: number;
    open_now: number;
    chats: number;
    messages: number;
    first_replies: number;
    avg_first_reply_min: number | null;
  }[];
  unassigned_now: number;
}
