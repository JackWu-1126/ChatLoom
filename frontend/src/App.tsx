import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { NavLink, Navigate, Route, Routes, useNavigate, useParams } from "react-router-dom";
import { api, AuthError, authApi, authHeaders, Availability, Bot, Me, Role, setCredential } from "./api";
import { PRODUCT_NAME, PRODUCT_TAGLINE } from "./brand";
import Overview from "./pages/Overview";
import FlowsPage from "./pages/FlowsPage";
import FlowEditor from "./pages/FlowEditor";
import TriggersPage from "./pages/TriggersPage";
import InboxPage from "./pages/InboxPage";
import ContactsPage from "./pages/ContactsPage";
import BroadcastPage from "./pages/BroadcastPage";
import SettingsPage from "./pages/SettingsPage";
import AiPage from "./pages/AiPage";
import CampaignsPage from "./pages/CampaignsPage";
import CampaignEditor from "./pages/CampaignEditor";
import JourneysPage from "./pages/JourneysPage";
import JourneyEditor from "./pages/JourneyEditor";
import LinksPage from "./pages/LinksPage";
import AnalyticsPage from "./pages/AnalyticsPage";
import UsersPage, { AccountPage } from "./pages/UsersPage";

interface BotCtx {
  bot: Bot;
  reloadBot: () => Promise<void>;
}

const BotContext = createContext<BotCtx | null>(null);
const MeContext = createContext<Me | null>(null);

export function useBot(): BotCtx {
  const ctx = useContext(BotContext);
  if (!ctx) throw new Error("useBot outside bot routes");
  return ctx;
}

export function useMe(): Me {
  const me = useContext(MeContext);
  if (!me) throw new Error("useMe outside the signed-in app");
  return me;
}

export default function App() {
  const [me, setMe] = useState<Me | null>(null);
  const [bots, setBots] = useState<Bot[] | null>(null);
  const [authed, setAuthed] = useState(true);

  const load = useCallback(async () => {
    try {
      const [who, list] = await Promise.all([api<Me>("/me"), api<Bot[]>("/bots")]);
      setMe(who);
      setBots(list);
      setAuthed(true);
    } catch (e) {
      if (e instanceof AuthError) setAuthed(false);
      else throw e;
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const logout = async () => {
    await authApi("/logout", "POST", undefined, authHeaders()).catch(() => undefined);
    setCredential(null);
    setMe(null);
    setAuthed(false);
  };

  if (!authed) return <Login onDone={load} />;
  if (bots === null || me === null) return <p className="main muted">載入中…</p>;

  return (
    <MeContext.Provider value={me}>
      <Routes>
        <Route path="/" element={bots.length ? <Navigate to={`/bots/${bots[0].id}`} replace /> : <NoBots onCreated={load} logout={logout} />} />
        <Route path="/new" element={<NoBots onCreated={load} logout={logout} />} />
        <Route path="/bots/:botId/*" element={<BotShell bots={bots} reloadBots={load} logout={logout} />} />
      </Routes>
    </MeContext.Provider>
  );
}

// ---- signing in ----------------------------------------------------------------

function Login({ onDone }: { onDone: () => Promise<void> }) {
  const [hasUsers, setHasUsers] = useState<boolean | null>(null);
  const [mode, setMode] = useState<"login" | "system">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [systemKey, setSystemKey] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    authApi<{ has_users: boolean }>("/status").then((s) => setHasUsers(s.has_users)).catch(() => setHasUsers(true));
  }, []);

  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      if (hasUsers === false) {
        const r = await authApi<{ token: string }>("/setup", "POST", { name, email, password }, { "X-Admin-Token": systemKey });
        setCredential({ kind: "session", token: r.token });
      } else if (mode === "system") {
        setCredential({ kind: "system", token: systemKey });
      } else {
        const r = await authApi<{ token: string }>("/login", "POST", { email, password });
        setCredential({ kind: "session", token: r.token });
      }
      await onDone();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  if (hasUsers === null) return <p className="main muted">載入中…</p>;
  const setup = hasUsers === false;

  return (
    <form className="card login stack" onSubmit={(e) => { e.preventDefault(); submit(); }}>
      <h1>{PRODUCT_NAME}</h1>
      <p className="muted">{setup ? "第一次使用：建立管理員帳號" : PRODUCT_TAGLINE}</p>
      {setup && (
        <>
          <label className="field">
            <span>管理金鑰（CHATLOOM_ADMIN_TOKEN，開發預設 dev-admin-token）</span>
            <input type="password" value={systemKey} onChange={(e) => setSystemKey(e.target.value)} required autoFocus />
          </label>
          <label className="field"><span>你的名字</span><input value={name} onChange={(e) => setName(e.target.value)} required /></label>
        </>
      )}
      {(setup || mode === "login") && (
        <>
          <label className="field"><span>Email</span><input type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required autoFocus={!setup} /></label>
          <label className="field">
            <span>密碼{setup && "（至少 8 個字元）"}</span>
            <input type="password" autoComplete={setup ? "new-password" : "current-password"} value={password} onChange={(e) => setPassword(e.target.value)} required minLength={setup ? 8 : undefined} />
          </label>
        </>
      )}
      {!setup && mode === "system" && (
        <label className="field">
          <span>系統管理金鑰（CHATLOOM_ADMIN_TOKEN）</span>
          <input type="password" value={systemKey} onChange={(e) => setSystemKey(e.target.value)} required autoFocus />
        </label>
      )}
      {error && <p className="error">{error}</p>}
      <button className="btn primary" disabled={busy}>{setup ? "建立並登入" : "登入"}</button>
      {!setup && (
        <button type="button" className="link-btn small" onClick={() => { setMode(mode === "login" ? "system" : "login"); setError(""); }}>
          {mode === "login" ? "改用系統管理金鑰登入" : "改用 Email 登入"}
        </button>
      )}
    </form>
  );
}

function NoBots({ onCreated, logout }: { onCreated: () => Promise<void>; logout: () => void }) {
  const me = useMe();
  const [name, setName] = useState("");
  const navigate = useNavigate();
  if (me.role !== "admin") {
    return (
      <div className="card login stack">
        <h1>{PRODUCT_NAME}</h1>
        <p>你的帳號還沒有被指派任何機器人，請聯絡管理員。</p>
        <button className="btn" onClick={logout}>登出</button>
      </div>
    );
  }
  return (
    <form
      className="card login stack"
      onSubmit={async (e) => {
        e.preventDefault();
        const bot = await api<Bot>("/bots", "POST", { name });
        await onCreated();
        navigate(`/bots/${bot.id}/settings`);
      }}
    >
      <h1>建立機器人</h1>
      <label className="field">
        <span>名稱（例如品牌名稱）</span>
        <input value={name} onChange={(e) => setName(e.target.value)} required autoFocus />
      </label>
      <button className="btn primary">建立</button>
    </form>
  );
}

// ---- shell ---------------------------------------------------------------------

const NAV: { to: string; label: string; end?: boolean; roles?: Role[] }[] = [
  { to: "", label: "總覽", end: true },
  { to: "flows", label: "機器人腳本", roles: ["admin", "marketer"] },
  { to: "triggers", label: "關鍵字回覆", roles: ["admin", "marketer"] },
  { to: "ai", label: "AI 客服", roles: ["admin", "marketer"] },
  { to: "inbox", label: "即時客服" },
  { to: "contacts", label: "受眾與標籤" },
  { to: "broadcasts", label: "分眾推播", roles: ["admin", "marketer"] },
  { to: "campaigns", label: "行銷套件", roles: ["admin", "marketer"] },
  { to: "journeys", label: "用戶旅程", roles: ["admin", "marketer"] },
  { to: "links", label: "導流工具", roles: ["admin", "marketer"] },
  { to: "analytics", label: "數據報表" },
  { to: "settings", label: "渠道設定", roles: ["admin", "marketer"] },
  { to: "users", label: "帳號管理", roles: ["admin"] },
];

function BotShell({ bots, reloadBots, logout }: { bots: Bot[]; reloadBots: () => Promise<void>; logout: () => void }) {
  const { botId, "*": subpath = "" } = useParams();
  const navigate = useNavigate();
  const me = useMe();
  const bot = bots.find((b) => String(b.id) === botId);
  if (!bot) return <Navigate to="/" replace />;
  const nav = NAV.filter((n) => !n.roles || n.roles.includes(me.role));
  // e.g. an agent signing in on a page a previous admin left open: send them to the overview.
  const section = NAV.find((n) => n.to && n.to === subpath.split("/")[0]);
  if (section?.roles && !section.roles.includes(me.role)) return <Navigate to={`/bots/${bot.id}`} replace />;

  return (
    <BotContext.Provider value={{ bot, reloadBot: reloadBots }}>
      <div className="layout">
        <nav className="sidebar" aria-label="主選單">
          <div className="brand">{PRODUCT_NAME}</div>
          <select
            aria-label="切換機器人"
            value={bot.id}
            onChange={(e) => (e.target.value === "new" ? navigate("/new") : navigate(`/bots/${e.target.value}`))}
          >
            {bots.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
            {me.role === "admin" && <option value="new">＋ 新增機器人</option>}
          </select>
          {nav.map((n) => (
            <NavLink key={n.to} to={`/bots/${bot.id}/${n.to}`} end={n.end} className="nav-link">
              {n.label}
            </NavLink>
          ))}
          <div className="account">
            {me.user && <AvailabilitySwitch />}
            <NavLink to={`/bots/${bot.id}/account`} className="nav-link">
              <span>
                {me.user?.name ?? "系統金鑰"}
                <span className="muted small">　{me.role_label}</span>
              </span>
            </NavLink>
            <button type="button" className="nav-link link-btn" onClick={logout}>登出</button>
          </div>
        </nav>
        <main className="main">
          <Routes>
            <Route index element={<Overview />} />
            <Route path="flows" element={<FlowsPage />} />
            <Route path="flows/:flowId" element={<FlowEditor />} />
            <Route path="triggers" element={<TriggersPage />} />
            <Route path="inbox" element={<InboxPage />} />
            <Route path="contacts" element={<ContactsPage />} />
            <Route path="broadcasts" element={<BroadcastPage />} />
            <Route path="settings" element={<SettingsPage />} />
            <Route path="ai" element={<AiPage />} />
            <Route path="campaigns" element={<CampaignsPage />} />
            <Route path="campaigns/:campaignId" element={<CampaignEditor />} />
            <Route path="journeys" element={<JourneysPage />} />
            <Route path="journeys/:journeyId" element={<JourneyEditor />} />
            <Route path="links" element={<LinksPage />} />
            <Route path="analytics" element={<AnalyticsPage />} />
            <Route path="users" element={<UsersPage bots={bots} />} />
            <Route path="account" element={<AccountPage />} />
          </Routes>
        </main>
      </div>
    </BotContext.Provider>
  );
}

function AvailabilitySwitch() {
  const [state, setState] = useState<Availability | null>(null);
  useEffect(() => {
    api<Availability>("/me/availability").then(setState).catch(() => undefined);
  }, []);
  if (!state) return null;
  const toggle = async () => setState(await api<Availability>("/me/availability", "PATCH", { available: !state.available }));
  const label = !state.available ? "離開" : state.on_duty ? "上線中" : "非值班時段";
  return (
    <button type="button" className="nav-link link-btn" onClick={toggle} aria-pressed={state.available} title="上線中才會被自動指派對話">
      <span><span className={`dot ${state.available && state.on_duty ? "ok" : "off"}`} /> {label}</span>
      <span className="small">{state.available ? "設為離開" : "設為上線"}</span>
    </button>
  );
}
