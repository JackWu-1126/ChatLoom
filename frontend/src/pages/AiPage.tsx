import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { AiConfig, AiInsights, AiOutcome, AiResult, AiStats, api, KnowledgeItem } from "../api";
import { useBot } from "../App";
import { useLoad } from "../useLoad";

type Tab = "settings" | "knowledge" | "test" | "stats";
type Draft = { kind: "faq" | "doc"; title: string; content: string };

const TABS: { id: Tab; label: string }[] = [
  { id: "settings", label: "設定" },
  { id: "knowledge", label: "知識庫" },
  { id: "test", label: "測試" },
  { id: "stats", label: "分析" },
];

const MODELS = [
  { id: "claude-opus-5-5", label: "Claude Opus 5.5（最佳品質）" },
  { id: "claude-sonnet-5-5", label: "Claude Sonnet 5.5（較快、較省）" },
  { id: "claude-haiku-5-5", label: "Claude Haiku 5.5（最快、最省）" },
];

export const OUTCOME_LABEL: Record<AiOutcome, string> = {
  answered: "已回答",
  verbatim: "自訂答案",
  unknown: "沒有資料",
  handoff: "轉真人",
  error: "錯誤",
};

const OUTCOME_CLASS: Record<AiOutcome, string> = {
  answered: "badge open",
  verbatim: "badge open",
  unknown: "badge pending",
  handoff: "badge pending",
  error: "badge error",
};

export function OutcomeBadge({ outcome }: { outcome: AiOutcome }) {
  return <span className={OUTCOME_CLASS[outcome]}>{OUTCOME_LABEL[outcome]}</span>;
}

const errorText = (e: unknown) => (e instanceof Error ? e.message : String(e));

export default function AiPage() {
  const [tab, setTab] = useState<Tab>("settings");
  const [draft, setDraft] = useState<Draft | null>(null);

  const addToKnowledge = (title: string, content = "") => {
    setDraft({ kind: "faq", title, content });
    setTab("knowledge");
  };

  return (
    <div className="stack">
      <h1>AI 客服</h1>
      <div className="tabs card" role="tablist">
        {TABS.map((t) => (
          <button key={t.id} role="tab" aria-selected={tab === t.id} className={tab === t.id ? "active" : ""} onClick={() => setTab(t.id)}>
            {t.label}
          </button>
        ))}
      </div>
      {tab === "settings" && <SettingsTab />}
      {tab === "knowledge" && <KnowledgeTab draft={draft} clearDraft={() => setDraft(null)} />}
      {tab === "test" && <TestTab />}
      {tab === "stats" && <StatsTab onAdd={addToKnowledge} />}
    </div>
  );
}

// ---- settings ----------------------------------------------------------------

function SettingsTab() {
  const { bot } = useBot();
  const [cfg, reload, loadError] = useLoad<AiConfig>(`/bots/${bot.id}/ai/config`);
  const [form, setForm] = useState<AiConfig | null>(null);
  const [tags, setTags] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [status, setStatus] = useState("");

  useEffect(() => {
    if (cfg) {
      setForm(cfg);
      setTags(cfg.tag_candidates.join(", "));
    }
  }, [cfg]);

  if (loadError) return <p className="error">無法載入 AI 設定：{loadError}（請確認後端已重新啟動到最新版本）</p>;
  if (!form || !cfg) return <p className="muted">載入中…</p>;
  const set = (patch: Partial<AiConfig>) => setForm({ ...form, ...patch });

  const save = async (extra: Record<string, unknown> = {}) => {
    try {
      await api(`/bots/${bot.id}/ai/config`, "PATCH", {
        enabled: form.enabled,
        model: form.model,
        persona: form.persona,
        unknown_text: form.unknown_text,
        handoff_text: form.handoff_text,
        max_misses: form.max_misses,
        auto_tag: form.auto_tag,
        tag_candidates: tags.split(/[,，\n]/),
        ...(apiKey ? { api_key: apiKey.trim() } : {}),
        ...extra,
      });
      setApiKey("");
      await reload();
      setStatus("已儲存");
    } catch (e) {
      setStatus(errorText(e));
    }
  };

  const keySource = cfg.api_key_set ? "使用此機器人專屬的 API key" : cfg.env_key_set ? "使用伺服器環境變數 ANTHROPIC_API_KEY" : "⚠ 尚未設定 API key，AI 無法回答";

  return (
    <form className="stack" onSubmit={(e) => { e.preventDefault(); save(); }}>
      {status && <p className="muted">{status}</p>}
      <div className="grid-2">
        <div className="card stack">
          <h2>回答時機</h2>
          <label className="row">
            <input type="checkbox" checked={form.enabled} onChange={(e) => set({ enabled: e.target.checked })} />
            <span>沒有符合關鍵字時，由 AI 依知識庫回答</span>
          </label>
          <p className="muted small">
            開啟後會取代「預設回覆腳本」；AI 連線失敗時才執行預設回覆腳本。也可以在<Link to={`/bots/${bot.id}/flows`}>機器人腳本</Link>放「AI 回答」節點，只在特定流程中交給 AI（不受此開關影響）。
          </p>
          <label className="field">
            <span>答不出來時回覆（留空用預設文字）</span>
            <textarea value={form.unknown_text} placeholder="抱歉，這個問題我目前沒有相關資料。您可以換個方式描述，或請專人為您服務。" onChange={(e) => set({ unknown_text: e.target.value })} />
          </label>
          <label className="field">
            <span>轉真人客服時回覆（留空用預設文字）</span>
            <input value={form.handoff_text} placeholder="已為您轉接專人客服，請稍候。" onChange={(e) => set({ handoff_text: e.target.value })} />
          </label>
          <label className="field">
            <span>防鬼打牆：連續幾題答不出來就轉真人（0 = 不自動轉）</span>
            <input type="number" min={0} max={10} value={form.max_misses} onChange={(e) => set({ max_misses: Number(e.target.value) })} />
          </label>
        </div>

        <div className="card stack">
          <h2>品牌語氣</h2>
          <label className="field">
            <span>AI 的說話方式與補充說明</span>
            <textarea
              rows={7}
              value={form.persona}
              placeholder={"例如：\n- 自稱「小幫手」，語氣親切，適度使用 emoji\n- 推薦商品時附上官網連結 https://…\n- 不要承諾到貨日期"}
              onChange={(e) => set({ persona: e.target.value })}
            />
          </label>
          <h2>AI 貼標</h2>
          <label className="row">
            <input type="checkbox" checked={form.auto_tag} onChange={(e) => set({ auto_tag: e.target.checked })} />
            <span>依對話內容自動貼標（只會從下面的清單挑選）</span>
          </label>
          <label className="field">
            <span>允許的標籤（逗號分隔）</span>
            <input value={tags} placeholder="想買保養品, 詢問退貨, 價格敏感" onChange={(e) => setTags(e.target.value)} />
          </label>
        </div>

        <div className="card stack">
          <h2>Claude 模型與金鑰</h2>
          <label className="field">
            <span>模型</span>
            <select value={form.model} onChange={(e) => set({ model: e.target.value })}>
              <option value="">伺服器預設（{cfg.default_model}）</option>
              {MODELS.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
            </select>
          </label>
          <label className="field">
            <span>專屬 API key（選填，留空則不變）</span>
            <input type="password" value={apiKey} onChange={(e) => setApiKey(e.target.value)} autoComplete="off" placeholder="sk-ant-…" />
          </label>
          <p className={cfg.api_key_set || cfg.env_key_set ? "muted small" : "error small"}>{keySource}</p>
          {cfg.api_key_set && (
            <button type="button" className="btn small" onClick={() => save({ api_key: "" })}>
              移除專屬 key，改用環境變數
            </button>
          )}
        </div>
      </div>
      <div className="row">
        <button className="btn primary">儲存設定</button>
      </div>
    </form>
  );
}

// ---- knowledge base ------------------------------------------------------------

const EMPTY_ITEM = { kind: "faq" as const, title: "", content: "", verbatim: false, enabled: true };

function KnowledgeTab({ draft, clearDraft }: { draft: Draft | null; clearDraft: () => void }) {
  const { bot } = useBot();
  const [items, reload] = useLoad<KnowledgeItem[]>(`/bots/${bot.id}/knowledge`);
  const [editing, setEditing] = useState<number | null>(null);
  const [form, setForm] = useState<Omit<KnowledgeItem, "id" | "updated_at">>(EMPTY_ITEM);
  const [paste, setPaste] = useState("");
  const [filter, setFilter] = useState<"all" | "faq" | "doc">("all");
  const [status, setStatus] = useState("");

  useEffect(() => {
    if (draft) {
      setEditing(null);
      setForm({ ...EMPTY_ITEM, ...draft });
      clearDraft();
    }
  }, [draft, clearDraft]);

  const save = async () => {
    try {
      if (editing) await api(`/knowledge/${editing}`, "PUT", form);
      else await api(`/bots/${bot.id}/knowledge`, "POST", form);
      setEditing(null);
      setForm(EMPTY_ITEM);
      setStatus("已儲存");
      reload();
    } catch (e) {
      setStatus(errorText(e));
    }
  };

  const importRows = async () => {
    // Spreadsheet cells paste as tab-separated lines; plain text may use the first comma instead.
    const rows = paste
      .split(/\r?\n/)
      .map((line) => (line.includes("\t") ? line.split("\t") : line.split(/[,，](.*)/s)))
      .filter((cells) => cells.length >= 2)
      .map((cells) => [cells[0].trim(), cells[1].trim()]);
    if (!rows.length) return setStatus("沒有讀到「問題、答案」兩欄的資料");
    try {
      const r = await api<{ added: number }>(`/bots/${bot.id}/knowledge/import`, "POST", { rows });
      setPaste("");
      setStatus(`已匯入 ${r.added} 筆 FAQ`);
      reload();
    } catch (e) {
      setStatus(errorText(e));
    }
  };

  const shown = items?.filter((k) => filter === "all" || k.kind === filter);

  return (
    <div className="stack">
      {status && <p className="muted">{status}</p>}
      <div className="grid-2">
        <form className="card stack" onSubmit={(e) => { e.preventDefault(); save(); }}>
          <h2>{editing ? "編輯條目" : "新增條目"}</h2>
          <div className="row">
            <label className="row"><input type="radio" checked={form.kind === "faq"} onChange={() => setForm({ ...form, kind: "faq" })} /> FAQ 問答</label>
            <label className="row"><input type="radio" checked={form.kind === "doc"} onChange={() => setForm({ ...form, kind: "doc", verbatim: false })} /> 文件</label>
          </div>
          <label className="field">
            <span>{form.kind === "faq" ? "問題" : "文件名稱"}</span>
            <input value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} required />
          </label>
          <label className="field">
            <span>{form.kind === "faq" ? "答案" : "內容（貼上商品說明、退換貨政策、會員條款等文字）"}</span>
            <textarea rows={form.kind === "faq" ? 4 : 10} value={form.content} onChange={(e) => setForm({ ...form, content: e.target.value })} required />
          </label>
          {form.kind === "faq" && (
            <label className="row">
              <input type="checkbox" checked={form.verbatim} onChange={(e) => setForm({ ...form, verbatim: e.target.checked })} />
              <span>自訂答案：AI 判斷是這題時，照原文回覆不改寫</span>
            </label>
          )}
          <label className="row">
            <input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} />
            <span>啟用</span>
          </label>
          <div className="row">
            <button className="btn primary">{editing ? "儲存" : "新增"}</button>
            {editing && <button type="button" className="btn" onClick={() => { setEditing(null); setForm(EMPTY_ITEM); }}>取消</button>}
          </div>
        </form>

        <div className="card stack">
          <h2>從試算表匯入 FAQ</h2>
          <p className="muted small">在 Excel / Google 試算表選取「問題」「答案」兩欄複製，貼在下面。每列一題。</p>
          <textarea rows={8} value={paste} onChange={(e) => setPaste(e.target.value)} placeholder={"營業時間？\t平日 10:00-21:00\n可以退貨嗎？\t收到商品 7 天內可退"} />
          <div className="row"><button className="btn" disabled={!paste.trim()} onClick={importRows}>匯入</button></div>
        </div>
      </div>

      <div className="card stack">
        <div className="row">
          <h2 className="grow" style={{ margin: 0 }}>知識條目（{items?.length ?? 0}）</h2>
          <select style={{ width: "auto" }} value={filter} onChange={(e) => setFilter(e.target.value as typeof filter)} aria-label="篩選類型">
            <option value="all">全部</option>
            <option value="faq">FAQ</option>
            <option value="doc">文件</option>
          </select>
        </div>
        <div className="table-wrap">
          <table>
            <thead><tr><th>類型</th><th>問題 / 名稱</th><th>內容</th><th /></tr></thead>
            <tbody>
              {shown?.map((k) => (
                <tr key={k.id} className={k.enabled ? "" : "muted"}>
                  <td>
                    <span className="badge">{k.kind === "faq" ? "FAQ" : "文件"}</span>
                    {k.verbatim && <div className="small muted">自訂答案</div>}
                    {!k.enabled && <div className="small muted">已停用</div>}
                  </td>
                  <td>{k.title}</td>
                  <td className="small clamp">{k.content}</td>
                  <td>
                    <div className="row" style={{ flexWrap: "nowrap" }}>
                      <button className="btn small" onClick={() => { setEditing(k.id); setForm({ kind: k.kind, title: k.title, content: k.content, verbatim: k.verbatim, enabled: k.enabled }); window.scrollTo({ top: 0 }); }}>編輯</button>
                      <button className="btn small danger" onClick={async () => { if (confirm(`刪除「${k.title}」？`)) { await api(`/knowledge/${k.id}`, "DELETE"); reload(); } }}>刪除</button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {items?.length === 0 && <p className="muted">還沒有資料。先新增幾題常見問答，或貼上一份商品說明文件。</p>}
      </div>
    </div>
  );
}

// ---- test panel ----------------------------------------------------------------

interface TestTurn {
  role: "user" | "assistant";
  text: string;
  result?: AiResult;
}

function TestTab() {
  const { bot } = useBot();
  const [turns, setTurns] = useState<TestTurn[]>([]);
  const [text, setText] = useState("");
  const [instructions, setInstructions] = useState("");
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState<AiResult | null>(null);

  const send = async () => {
    const next: TestTurn[] = [...turns, { role: "user", text: text.trim() }];
    setTurns(next);
    setText("");
    setBusy(true);
    try {
      const result = await api<AiResult>(`/bots/${bot.id}/ai/test`, "POST", {
        turns: next.map(({ role, text }) => ({ role, text })).slice(-40),
        instructions,
      });
      setTurns([...next, { role: "assistant", text: result.reply || `（${result.error || "沒有回覆"}）`, result }]);
      setSelected(result);
    } catch (e) {
      setTurns([...next, { role: "assistant", text: `（${errorText(e)}）` }]);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="ai-test">
      <div className="card chat">
        <div className="chat-log" aria-live="polite">
          {turns.length === 0 && <p className="sys">在這裡模擬顧客提問，不會記錄、貼標或轉真人。</p>}
          {turns.map((t, i) =>
            t.role === "user" ? (
              <div key={i} className="bubble in">{t.text}</div>
            ) : (
              <button key={i} className={`bubble out bubble-btn${t.result === selected ? " picked" : ""}`} onClick={() => t.result && setSelected(t.result)}>
                {t.result && <div className="who"><OutcomeBadge outcome={t.result.outcome} /></div>}
                {t.text}
              </button>
            ),
          )}
          {busy && <p className="sys">AI 思考中…</p>}
        </div>
        <form className="chat-form" onSubmit={(e) => { e.preventDefault(); if (text.trim() && !busy) send(); }}>
          <input className="grow" value={text} onChange={(e) => setText(e.target.value)} placeholder="輸入顧客的問題" aria-label="測試訊息" />
          <button className="btn primary" disabled={busy || !text.trim()}>送出</button>
          <button type="button" className="btn" onClick={() => { setTurns([]); setSelected(null); }}>重來</button>
        </form>
      </div>
      <div className="card stack panel">
        <label className="field">
          <span>模擬腳本節點的額外指示（選填）</span>
          <textarea value={instructions} onChange={(e) => setInstructions(e.target.value)} />
        </label>
        {selected ? <ResultDetail result={selected} /> : <p className="muted small">點選 AI 的回覆，查看它參考了哪些知識條目。</p>}
      </div>
    </div>
  );
}

function ResultDetail({ result }: { result: AiResult }) {
  return (
    <div className="stack">
      <div className="row">
        <OutcomeBadge outcome={result.outcome} />
        {result.input_tokens > 0 && <span className="muted small">tokens：輸入 {result.input_tokens}／輸出 {result.output_tokens}</span>}
      </div>
      {result.error && <p className="error small">{result.error}</p>}
      {result.tags.length > 0 && (
        <div className="row">{result.tags.map((t) => <span key={t} className="tag ai">{t}</span>)}</div>
      )}
      <h3>檢索到的知識（依相關度）</h3>
      {result.passages.length === 0 && <p className="muted small">知識庫沒有找到相關內容。</p>}
      {result.passages.map((p, i) => (
        <div key={i} className={`list-item small${result.used_ids.includes(p.item_id) ? " used" : ""}`}>
          <div className="row">
            <strong className="grow">{p.title}</strong>
            {result.used_ids.includes(p.item_id) && <span className="badge open">有引用</span>}
            <span className="muted">{p.score}</span>
          </div>
          <div className="muted clamp">{p.text}</div>
        </div>
      ))}
    </div>
  );
}

// ---- analytics -----------------------------------------------------------------

function StatsTab({ onAdd }: { onAdd: (title: string, content?: string) => void }) {
  const { bot } = useBot();
  const [days, setDays] = useState(30);
  const [stats] = useLoad<AiStats>(`/bots/${bot.id}/ai/stats?days=${days}`);
  const [insights, setInsights] = useState<AiInsights | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const analyse = async () => {
    setBusy(true);
    setError("");
    try {
      setInsights(await api<AiInsights>(`/bots/${bot.id}/ai/insights?days=${days}`, "POST"));
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const pct = (n: number) => `${Math.round(n * 100)}%`;
  const maxDay = Math.max(1, ...(stats?.daily.map((d) => d.total) ?? []));

  return (
    <div className="stack">
      <div className="row">
        <span>期間</span>
        <select style={{ width: "auto" }} value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="統計期間">
          <option value={7}>最近 7 天</option>
          <option value={30}>最近 30 天</option>
          <option value={90}>最近 90 天</option>
        </select>
      </div>
      <div className="grid-4">
        <div className="card"><div className="muted small">AI 回答次數</div><div className="stat">{stats?.total ?? "–"}</div></div>
        <div className="card"><div className="muted small">成功回答率</div><div className="stat">{stats ? pct(stats.resolved_rate) : "–"}</div></div>
        <div className="card"><div className="muted small">轉真人比例</div><div className="stat">{stats ? pct(stats.handoff_rate) : "–"}</div></div>
        <div className="card">
          <div className="muted small">Token 用量</div>
          <div className="stat">{stats ? ((stats.tokens.input + stats.tokens.output) / 1000).toFixed(1) + "k" : "–"}</div>
          {stats && <div className="muted small">輸入 {stats.tokens.input.toLocaleString()}／輸出 {stats.tokens.output.toLocaleString()}</div>}
        </div>
      </div>

      <div className="card stack">
        <div className="row">
          <h2 className="grow" style={{ margin: 0 }}>AI 分析</h2>
          <button className="btn primary" onClick={analyse} disabled={busy || !stats?.total}>{busy ? "分析中…" : "請 AI 歸納顧客問題"}</button>
        </div>
        <p className="muted small">把這段期間顧客問 AI 的問題交給 Claude，整理出熱門主題與知識庫缺口。</p>
        {error && <p className="error">{error}</p>}
        {insights && (
          <div className="stack">
            <p>{insights.summary}</p>
            <div className="grid-2">
              <div className="stack">
                <h3>熱門主題（{insights.question_count} 題）</h3>
                {insights.themes.map((t, i) => (
                  <div key={i} className="list-item small">
                    <div className="row"><strong className="grow">{t.name}</strong><span className="muted">約 {t.count} 題</span></div>
                    <div className="muted">{t.examples.map((ex) => `「${ex}」`).join(" ")}</div>
                  </div>
                ))}
              </div>
              <div className="stack">
                <h3>建議補充的知識</h3>
                {insights.gaps.length === 0 && <p className="muted small">沒有明顯缺口。</p>}
                {insights.gaps.map((g, i) => (
                  <div key={i} className="list-item small">
                    <div className="row"><strong className="grow">{g.question}</strong><button className="btn small" onClick={() => onAdd(g.question)}>加入知識庫</button></div>
                    <div className="muted">{g.suggestion}</div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}
      </div>

      <div className="grid-2">
        <div className="card stack">
          <h2>每日結果</h2>
          {stats?.daily.length === 0 && <p className="muted small">這段期間沒有紀錄。</p>}
          {stats?.daily.map((d) => (
            <div key={d.date} className="day-row small">
              <span className="muted">{d.date.slice(5)}</span>
              <div className="day-bar" style={{ width: `${(d.total / maxDay) * 100}%` }} title={`已回答 ${d.resolved}、沒有資料 ${d.unknown}、轉真人／錯誤 ${d.handoff}`}>
                <span className="seg ok" style={{ flex: d.resolved }} />
                <span className="seg miss" style={{ flex: d.unknown }} />
                <span className="seg hand" style={{ flex: d.handoff }} />
              </div>
              <span>{d.total}</span>
            </div>
          ))}
          {!!stats?.daily.length && (
            <div className="row small muted">
              <span><span className="dot ok" /> 已回答</span>
              <span><span className="dot miss" /> 沒有資料</span>
              <span><span className="dot hand" /> 轉真人／錯誤</span>
            </div>
          )}
        </div>
        <div className="card stack">
          <h2>最常被引用的知識</h2>
          {stats?.top_items.length === 0 && <p className="muted small">尚無引用。</p>}
          {stats?.top_items.map((t) => (
            <div key={t.id} className="row small"><span className="grow">{t.title}</span><span className="muted">{t.count} 次</span></div>
          ))}
          <h2>AI 標籤</h2>
          {stats?.top_tags.length === 0 && <p className="muted small">尚未貼標。</p>}
          <div className="row">{stats?.top_tags.map((t) => <span key={t.name} className="tag ai">{t.name} · {t.count}</span>)}</div>
        </div>
      </div>

      <div className="card stack">
        <h2>沒答出來的問題</h2>
        <div className="table-wrap">
          <table>
            <thead><tr><th>時間</th><th>結果</th><th>問題</th><th /></tr></thead>
            <tbody>
              {stats?.unanswered.map((u) => (
                <tr key={u.id}>
                  <td className="small muted">{new Date(u.created_at).toLocaleString()}</td>
                  <td><OutcomeBadge outcome={u.outcome} />{u.error && <div className="small error">{u.error}</div>}</td>
                  <td>{u.question}</td>
                  <td>
                    <div className="row" style={{ flexWrap: "nowrap" }}>
                      <button className="btn small" onClick={() => onAdd(u.question)}>加入知識庫</button>
                      {u.contact_id && <Link className="btn small" to={`/bots/${bot.id}/inbox?contact=${u.contact_id}`}>對話</Link>}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {stats?.unanswered.length === 0 && <p className="muted small">都有答出來 🎉</p>}
      </div>
    </div>
  );
}
