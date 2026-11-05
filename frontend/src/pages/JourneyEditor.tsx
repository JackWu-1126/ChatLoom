import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { addEdge, Background, Connection, Controls, Edge, MiniMap, ReactFlow, useEdgesState, useNodesState } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { api, Condition, Graph, Journey, JourneyStats, Tag } from "../api";
import { useBot } from "../App";
import { useLoad } from "../useLoad";
import JourneyNodeView, { JourneyNode } from "../journey/JourneyNodeView";
import JourneyNodeForm, { ConditionList } from "../journey/JourneyNodeForm";
import { JADDABLE, JKINDS, JourneyData, jOutHandles } from "../journey/journeyTypes";

const nodeTypes = Object.fromEntries(Object.keys(JKINDS).map((k) => [k, JourneyNodeView]));
const newId = (kind: string) => `${kind}-${Math.random().toString(36).slice(2, 8)}`;
const pct = (n: number, d: number) => (d ? `${Math.round((n / d) * 100)}%` : "—");

export default function JourneyEditor() {
  const { journeyId } = useParams();
  const { bot } = useBot();
  const navigate = useNavigate();
  const [journey, reloadJourney] = useLoad<Journey>(`/journeys/${journeyId}`);
  const [stats, reloadStats] = useLoad<JourneyStats>(`/journeys/${journeyId}/stats`, 10000);
  const [tags] = useLoad<Tag[]>(`/bots/${bot.id}/tags`);

  const [name, setName] = useState("");
  const [goalTag, setGoalTag] = useState("");
  const [reentry, setReentry] = useState(false);
  const [nodes, setNodes, onNodesChange] = useNodesState<JourneyNode>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [dirty, setDirty] = useState(false);
  const [status, setStatus] = useState("");
  const [audience, setAudience] = useState<Condition[]>([]);

  useEffect(() => {
    if (!journey) return;
    setName(journey.name);
    setGoalTag(journey.goal_tag);
    setReentry(journey.allow_reentry);
    setNodes(journey.graph.nodes.map((n) => ({ ...n, data: n.data as JourneyData, deletable: n.type !== "trigger" })));
    setEdges(journey.graph.edges.map((e) => ({ ...e, sourceHandle: e.sourceHandle ?? "next" })));
    setDirty(false);
  }, [journey, setNodes, setEdges]);

  // Show live counts on each node without marking the journey as edited.
  useEffect(() => {
    if (!stats) return;
    setNodes((nds) => nds.map((n) => ({ ...n, data: { ...n.data, __stats: stats.nodes[n.id] } })));
  }, [stats, journey, setNodes]);

  const selected = useMemo(() => nodes.find((n) => n.id === selectedId) || null, [nodes, selectedId]);
  const triggerEvent = nodes.find((n) => n.type === "trigger")?.data.event;
  const touch = () => { setDirty(true); setStatus("尚未儲存"); };

  const onConnect = useCallback(
    (c: Connection) => {
      setEdges((eds) => addEdge({ ...c, id: `e-${c.source}-${c.sourceHandle}-${c.target}` }, eds.filter((e) => !(e.source === c.source && e.sourceHandle === c.sourceHandle))));
      touch();
    },
    [setEdges],
  );

  const addNode = (kind: string) => {
    const last = nodes[nodes.length - 1];
    const node: JourneyNode = { id: newId(kind), type: kind, position: { x: (last?.position.x ?? 0) + 300, y: last?.position.y ?? 120 }, data: structuredClone(JKINDS[kind].defaults) };
    setNodes((nds) => [...nds, node]);
    setSelectedId(node.id);
    touch();
  };

  const graphNow = (): Graph => {
    const valid = new Set(nodes.flatMap((n) => jOutHandles(n.type!, n.data).map((h) => `${n.id}|${h.id}`)));
    return {
      nodes: nodes.map((n) => {
        const { __stats, ...data } = n.data; // eslint-disable-line @typescript-eslint/no-unused-vars
        return { id: n.id, type: n.type!, position: n.position, data };
      }),
      edges: edges
        .filter((e) => valid.has(`${e.source}|${e.sourceHandle ?? "next"}`))
        .map((e) => ({ id: e.id, source: e.source, sourceHandle: e.sourceHandle ?? "next", target: e.target })),
    };
  };

  const save = async (extra: Record<string, unknown> = {}) => {
    setStatus("儲存中…");
    try {
      await api(`/journeys/${journeyId}`, "PATCH", { name, goal_tag: goalTag, allow_reentry: reentry, graph: graphNow(), ...extra });
      await reloadJourney();
      reloadStats();
      setStatus("已儲存");
      setDirty(false);
    } catch (e) {
      setStatus(`儲存失敗：${e instanceof Error ? e.message : e}`);
    }
  };

  const toggleActive = async () => {
    if (!journey) return;
    if (journey.active && !confirm("停用後，正在旅程中的用戶都會離開，之後排定的推送不會再送出。確定停用？")) return;
    await save({ active: !journey.active });
  };

  const enroll = async () => {
    try {
      const r = await api<{ matched: number; added: number }>(`/journeys/${journeyId}/enroll`, "POST", { conditions: audience });
      setStatus(`符合 ${r.matched} 人，新加入 ${r.added} 人（已在旅程中或不可重複進入的會略過）`);
      reloadStats();
    } catch (e) {
      setStatus(e instanceof Error ? e.message : String(e));
    }
  };

  if (!journey) return <p className="muted">載入中…</p>;

  return (
    <div className="stack">
      <div className="row">
        <Link to={`/bots/${bot.id}/journeys`}>← 旅程列表</Link>
        <input style={{ maxWidth: 240 }} value={name} onChange={(e) => { setName(e.target.value); touch(); }} aria-label="旅程名稱" />
        <button className="btn primary" onClick={() => save()}>儲存</button>
        <span className="muted small">{status}</span>
        <span className="grow" />
        <label className="row small"><input type="checkbox" checked={reentry} onChange={(e) => { setReentry(e.target.checked); touch(); }} />允許重複進入</label>
        <label className="row small">
          轉換目標：被貼上
          <input style={{ width: 120 }} list="goal-tags" value={goalTag} placeholder="標籤" onChange={(e) => { setGoalTag(e.target.value); touch(); }} aria-label="轉換目標標籤" />
          <datalist id="goal-tags">{tags?.map((t) => <option key={t.id} value={t.name} />)}</datalist>
        </label>
        <button className={`btn${journey.active ? "" : " primary"}`} onClick={toggleActive}>{journey.active ? "停用" : dirty ? "儲存並啟用" : "啟用"}</button>
        <button className="btn small danger" onClick={async () => { if (confirm(`刪除旅程「${name}」與所有紀錄？`)) { await api(`/journeys/${journeyId}`, "DELETE"); navigate(`/bots/${bot.id}/journeys`); } }}>刪除</button>
      </div>

      {stats && (
        <div className="row small journey-summary">
          <span className={journey.active ? "badge open" : "badge"}>{journey.active ? "啟用中" : "停用"}</span>
          <span>進入 <b>{stats.runs}</b></span>
          <span>進行中 <b>{stats.active}</b></span>
          <span>完成 <b>{stats.done}</b></span>
          <span>中途離開 <b>{stats.exited}</b></span>
          {journey.goal_tag && <span>轉換 <b>{stats.converted}</b>（{pct(stats.converted, stats.runs)}）</span>}
        </div>
      )}

      <div className="row">
        <span className="muted small">新增節點：</span>
        {JADDABLE.map((k) => <button key={k} className="btn small" onClick={() => addNode(k)}>＋ {JKINDS[k].icon} {JKINDS[k].label}</button>)}
      </div>

      <div className="editor">
        <div className="canvas">
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            onNodesChange={(c) => { onNodesChange(c); if (c.some((x) => x.type === "position" || x.type === "remove")) touch(); }}
            onEdgesChange={(c) => { onEdgesChange(c); if (c.some((x) => x.type === "remove")) touch(); }}
            onConnect={onConnect}
            onNodeClick={(_, n) => setSelectedId(n.id)}
            onPaneClick={() => setSelectedId(null)}
            fitView
            deleteKeyCode={["Delete", "Backspace"]}
          >
            <Background />
            <Controls />
            <MiniMap pannable zoomable />
          </ReactFlow>
        </div>
        <aside className="card panel">
          {selected ? (
            <div className="stack">
              <h2>{JKINDS[selected.type!]?.icon} {JKINDS[selected.type!]?.label}</h2>
              <JourneyNodeForm
                kind={selected.type!}
                data={selected.data}
                onChange={(data) => { setNodes((nds) => nds.map((n) => (n.id === selected.id ? { ...n, data: { ...data, __stats: n.data.__stats } } : n))); touch(); }}
              />
              {selected.type !== "trigger" && (
                <button className="btn danger" onClick={() => { setNodes((nds) => nds.filter((n) => n.id !== selected.id)); setEdges((eds) => eds.filter((e) => e.source !== selected.id && e.target !== selected.id)); setSelectedId(null); touch(); }}>
                  刪除節點
                </button>
              )}
            </div>
          ) : (
            <div className="stack">
              {triggerEvent === "manual" && (
                <div className="stack">
                  <h2>依受眾加入</h2>
                  <ConditionList rules={audience} tags={tags || []} onChange={setAudience} />
                  <button className="btn primary" disabled={!journey.active} onClick={enroll}>把符合的用戶加入旅程</button>
                  {!journey.active && <p className="muted small">先啟用旅程才能加入用戶。</p>}
                </div>
              )}
              {stats?.splits.map((s) => (
                <div key={s.node_id} className="stack">
                  <h2>A/B 結果</h2>
                  <table>
                    <thead><tr><th>分支</th><th>人數</th><th>點擊</th><th>轉換</th></tr></thead>
                    <tbody>
                      {s.branches.map((b) => (
                        <tr key={b.label}>
                          <td>{b.label}{b.control && <span className="muted small">（控制組）</span>}</td>
                          <td>{b.entered}</td>
                          <td>{b.control ? "—" : pct(b.clicked, b.entered)}</td>
                          <td>{journey.goal_tag ? pct(b.converted, b.entered) : "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {!journey.goal_tag && <p className="muted small">在上方設定「轉換目標」標籤，就能比較各組轉換率。</p>}
                </div>
              ))}
              <div className="stack muted small">
                <h2>編輯方式</h2>
                <p style={{ margin: 0 }}>點節點編輯內容，從右側出口拖到下一個節點。節點上的數字是即時成效（每 10 秒更新）。</p>
                <p style={{ margin: 0 }}>轉換：用戶進入旅程後被貼上「轉換目標」標籤（腳本按鈕、問卷、客服手動都算），會歸功給他收到的最後一則推送。</p>
              </div>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
