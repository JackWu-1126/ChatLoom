import { useState } from "react";
import { api, Bot, Role, User } from "../api";
import { useMe } from "../App";
import { useLoad } from "../useLoad";
import { ShiftCard } from "./ServiceSettings";

const ROLE_INFO: Record<Role, { label: string; desc: string }> = {
  admin: { label: "管理員", desc: "所有機器人與功能，並可管理帳號" },
  marketer: { label: "行銷", desc: "被指派的機器人；除了 LINE 金鑰外都能設定" },
  agent: { label: "客服", desc: "被指派的機器人；回覆對話、貼標、核銷，其他只能看" },
};

const errorText = (e: unknown) => (e instanceof Error ? e.message : String(e));

function BotChecks({ bots, value, onChange }: { bots: Bot[]; value: number[]; onChange: (ids: number[]) => void }) {
  return (
    <div className="row">
      {bots.map((b) => (
        <label key={b.id} className="row small">
          <input
            type="checkbox"
            checked={value.includes(b.id)}
            onChange={(e) => onChange(e.target.checked ? [...value, b.id] : value.filter((x) => x !== b.id))}
          />
          {b.name}
        </label>
      ))}
    </div>
  );
}

export default function UsersPage({ bots }: { bots: Bot[] }) {
  const me = useMe();
  const [users, reload] = useLoad<User[]>(me.role === "admin" ? "/users" : null);
  const [form, setForm] = useState({ name: "", email: "", password: "", role: "agent" as Role, bot_ids: [] as number[] });
  const [status, setStatus] = useState("");

  if (me.role !== "admin") return <p className="muted">只有管理員可以管理帳號。</p>;

  const patch = async (u: User, body: Record<string, unknown>, done: string) => {
    try {
      await api(`/users/${u.id}`, "PATCH", body);
      setStatus(done);
      reload();
    } catch (e) {
      setStatus(errorText(e));
    }
  };

  return (
    <div className="stack">
      <h1>帳號管理</h1>
      {status && <p className="muted" role="status">{status}</p>}
      <form
        className="card stack"
        onSubmit={async (e) => {
          e.preventDefault();
          try {
            await api("/users", "POST", form);
            setStatus(`已建立 ${form.email}，請把 Email 和密碼告訴對方，登入後可自行修改密碼。`);
            setForm({ name: "", email: "", password: "", role: "agent", bot_ids: [] });
            reload();
          } catch (err) {
            setStatus(errorText(err));
          }
        }}
      >
        <h2>新增帳號</h2>
        <div className="grid-2" style={{ gap: 12 }}>
          <label className="field"><span>名字（客服回覆時會顯示在後台）</span><input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required /></label>
          <label className="field"><span>Email（登入帳號）</span><input type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} required /></label>
          <label className="field"><span>初始密碼（至少 8 個字元）</span><input type="text" autoComplete="off" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} required minLength={8} /></label>
          <label className="field">
            <span>角色</span>
            <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as Role })}>
              {(Object.keys(ROLE_INFO) as Role[]).map((r) => <option key={r} value={r}>{ROLE_INFO[r].label}：{ROLE_INFO[r].desc}</option>)}
            </select>
          </label>
        </div>
        {form.role !== "admin" && (
          <div className="field">
            <span>可以使用的機器人</span>
            <BotChecks bots={bots} value={form.bot_ids} onChange={(bot_ids) => setForm({ ...form, bot_ids })} />
          </div>
        )}
        <div className="row"><button className="btn primary">建立帳號</button></div>
      </form>

      <div className="card">
        <div className="table-wrap">
          <table>
            <thead><tr><th>帳號</th><th>角色</th><th>機器人</th><th>最近登入</th><th>狀態</th><th /></tr></thead>
            <tbody>
              {users?.map((u) => (
                <tr key={u.id} className={u.active ? "" : "muted"}>
                  <td><b>{u.name}</b>{me.user?.id === u.id && <span className="badge" style={{ marginLeft: 6 }}>你</span>}<div className="small muted">{u.email}</div></td>
                  <td>
                    <select style={{ width: "auto" }} value={u.role} aria-label={`${u.name} 的角色`} onChange={(e) => patch(u, { role: e.target.value }, `已將 ${u.name} 改為${ROLE_INFO[e.target.value as Role].label}`)}>
                      {(Object.keys(ROLE_INFO) as Role[]).map((r) => <option key={r} value={r}>{ROLE_INFO[r].label}</option>)}
                    </select>
                  </td>
                  <td>
                    {u.role === "admin" ? <span className="muted small">全部</span> : (
                      <BotChecks bots={bots} value={u.bot_ids} onChange={(bot_ids) => patch(u, { bot_ids }, `已更新 ${u.name} 的機器人權限`)} />
                    )}
                  </td>
                  <td className="small muted">{u.last_login_at ? new Date(u.last_login_at).toLocaleString() : "從未登入"}</td>
                  <td>{u.active ? <span className="badge open">啟用</span> : <span className="badge">停用</span>}</td>
                  <td>
                    <div className="row" style={{ flexWrap: "nowrap" }}>
                      <button className="btn small" onClick={() => {
                        const pw = prompt(`為 ${u.name} 設定新密碼（至少 8 個字元）。對方會被登出。`);
                        if (pw) patch(u, { password: pw }, `已重設 ${u.name} 的密碼`);
                      }}>重設密碼</button>
                      <button className="btn small" onClick={() => patch(u, { active: !u.active }, u.active ? `已停用 ${u.name}` : `已啟用 ${u.name}`)}>{u.active ? "停用" : "啟用"}</button>
                      <button className="btn small danger" onClick={async () => {
                        if (!confirm(`刪除帳號「${u.name}」？過去的客服回覆紀錄會保留，但不再顯示名字。`)) return;
                        try { await api(`/users/${u.id}`, "DELETE"); reload(); } catch (e) { setStatus(errorText(e)); }
                      }}>刪除</button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

export function AccountPage() {
  const me = useMe();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [status, setStatus] = useState("");

  if (!me.user) {
    return (
      <div className="card stack" style={{ maxWidth: 520 }}>
        <h1>系統金鑰</h1>
        <p className="muted">你正用 CHATLOOM_ADMIN_TOKEN 登入，擁有全部權限。建議到「帳號管理」建立個人帳號，日常改用 Email 登入。</p>
      </div>
    );
  }

  return (
    <div className="stack">
    <form
      className="card stack"
      style={{ maxWidth: 520 }}
      onSubmit={async (e) => {
        e.preventDefault();
        try {
          await api("/me/password", "POST", { current, new: next });
          setStatus("密碼已更新");
          setCurrent("");
          setNext("");
        } catch (err) {
          setStatus(err instanceof Error ? err.message : String(err));
        }
      }}
    >
      <h1>我的帳號</h1>
      <p className="muted">{me.user.name}・{me.user.email}・{me.role_label}</p>
      <h2>修改密碼</h2>
      <label className="field"><span>目前密碼</span><input type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} required /></label>
      <label className="field"><span>新密碼（至少 8 個字元）</span><input type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} required minLength={8} /></label>
      {status && <p className="muted" role="status">{status}</p>}
      <div className="row"><button className="btn primary">更新密碼</button></div>
    </form>
    <ShiftCard />
    </div>
  );
}
