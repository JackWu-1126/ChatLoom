import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  addEdge,
  Background,
  Connection,
  Controls,
  Edge,
  MiniMap,
  ReactFlow,
  useEdgesState,
  useNodesState,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { api, Flow, FlowSummary, Graph } from "../api";
import { useBot } from "../App";
import { useLoad } from "../useLoad";
import FlowNodeView, { FlowNode } from "../flow/FlowNodeView";
import NodeForm from "../flow/NodeForm";
import { ADDABLE, KINDS, NodeData, outHandles } from "../flow/nodeTypes";

const nodeTypes = Object.fromEntries(Object.keys(KINDS).map((k) => [k, FlowNodeView]));

function newId(kind: string) {
  return `${kind}-${Math.random().toString(36).slice(2, 8)}`;
}

export default function FlowEditor() {
  const { flowId } = useParams();
  const { bot, reloadBot } = useBot();
  const navigate = useNavigate();
  const [flow] = useLoad<Flow>(`/flows/${flowId}`);
  const [flows] = useLoad<FlowSummary[]>(`/bots/${bot.id}/flows`);

  const [name, setName] = useState("");
  const [nodes, setNodes, onNodesChange] = useNodesState<FlowNode>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [status, setStatus] = useState("");

  useEffect(() => {
    if (!flow) return;
    setName(flow.name);
    setNodes(flow.graph.nodes.map((n) => ({ ...n, data: n.data as NodeData, deletable: n.type !== "start" })));
    setEdges(flow.graph.edges.map((e) => ({ ...e, sourceHandle: e.sourceHandle ?? "next" })));
    setSelectedId(null);
  }, [flow, setNodes, setEdges]);

  const selected = useMemo(() => nodes.find((n) => n.id === selectedId) || null, [nodes, selectedId]);

  const onConnect = useCallback(
    (c: Connection) => {
      setEdges((eds) =>
        // One outgoing edge per handle: reconnecting replaces the old target.
        addEdge(
          { ...c, id: `e-${c.source}-${c.sourceHandle}-${c.target}` },
          eds.filter((e) => !(e.source === c.source && e.sourceHandle === c.sourceHandle)),
        ),
      );
      setStatus("尚未儲存");
    },
    [setEdges],
  );

  const addNode = (kind: string) => {
    const last = nodes[nodes.length - 1];
    const node: FlowNode = {
      id: newId(kind),
      type: kind,
      position: { x: (last?.position.x ?? 0) + 280, y: last?.position.y ?? 100 },
      data: structuredClone(KINDS[kind].defaults),
    };
    setNodes((nds) => [...nds, node]);
    setSelectedId(node.id);
    setStatus("尚未儲存");
  };

  const updateData = (data: NodeData) => {
    setNodes((nds) => nds.map((n) => (n.id === selectedId ? { ...n, data } : n)));
    setStatus("尚未儲存");
  };

  const save = async () => {
    // Drop edges whose source handle disappeared (e.g. a deleted button).
    const valid = new Set(nodes.flatMap((n) => outHandles(n.type!, n.data).map((h) => `${n.id}|${h.id}`)));
    const graph: Graph = {
      nodes: nodes.map((n) => ({ id: n.id, type: n.type!, position: n.position, data: n.data })),
      edges: edges
        .filter((e) => valid.has(`${e.source}|${e.sourceHandle ?? "next"}`))
        .map((e) => ({ id: e.id, source: e.source, sourceHandle: e.sourceHandle ?? "next", target: e.target })),
    };
    setStatus("儲存中…");
    try {
      await api(`/flows/${flowId}`, "PUT", { name, graph });
      setEdges(graph.edges);
      setStatus("已儲存");
    } catch (e) {
      setStatus(`儲存失敗：${e instanceof Error ? e.message : e}`);
    }
  };

  const setRole = async (field: "welcome_flow_id" | "fallback_flow_id") => {
    await api(`/bots/${bot.id}`, "PATCH", { [field]: Number(flowId) });
    await reloadBot();
  };

  const remove = async () => {
    if (!confirm(`刪除腳本「${name}」？關鍵字觸發也會一併刪除。`)) return;
    await api(`/flows/${flowId}`, "DELETE");
    await reloadBot();
    navigate(`/bots/${bot.id}/flows`);
  };

  if (!flow) return <p className="muted">載入中…</p>;
  const id = Number(flowId);

  return (
    <div className="stack">
      <div className="row">
        <Link to={`/bots/${bot.id}/flows`}>← 腳本列表</Link>
        <input style={{ maxWidth: 260 }} value={name} onChange={(e) => { setName(e.target.value); setStatus("尚未儲存"); }} aria-label="腳本名稱" />
        <button className="btn primary" onClick={save}>儲存</button>
        <span className="muted small">{status}</span>
        <span className="grow" />
        {bot.welcome_flow_id === id ? (
          <span className="badge open">歡迎腳本</span>
        ) : (
          <button className="btn small" onClick={() => setRole("welcome_flow_id")}>設為歡迎腳本</button>
        )}
        {bot.fallback_flow_id === id ? (
          <span className="badge open">預設回覆</span>
        ) : (
          <button className="btn small" onClick={() => setRole("fallback_flow_id")}>設為預設回覆</button>
        )}
        <a className="btn small" href={`/webchat/demo/${bot.id}`} target="_blank" rel="noreferrer">測試 ↗</a>
        <button className="btn small danger" onClick={remove}>刪除</button>
      </div>
      <div className="row">
        <span className="muted small">新增節點：</span>
        {ADDABLE.map((k) => (
          <button key={k} className="btn small" onClick={() => addNode(k)}>＋ {KINDS[k].label}</button>
        ))}
      </div>
      <div className="editor">
        <div className="canvas">
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            onNodesChange={(c) => { onNodesChange(c); if (c.some((x) => x.type !== "select" && x.type !== "dimensions")) setStatus("尚未儲存"); }}
            onEdgesChange={(c) => { onEdgesChange(c); if (c.some((x) => x.type === "remove")) setStatus("尚未儲存"); }}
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
              <h2>{KINDS[selected.type!]?.label}</h2>
              <NodeForm kind={selected.type!} data={selected.data} flows={flows || []} currentFlowId={id} onChange={updateData} />
              {selected.type !== "start" && (
                <button
                  className="btn danger"
                  onClick={() => {
                    setNodes((nds) => nds.filter((n) => n.id !== selected.id));
                    setEdges((eds) => eds.filter((e) => e.source !== selected.id && e.target !== selected.id));
                    setSelectedId(null);
                    setStatus("尚未儲存");
                  }}
                >
                  刪除節點
                </button>
              )}
            </div>
          ) : (
            <div className="stack muted">
              <h2>編輯方式</h2>
              <p>點選節點即可在這裡編輯內容。</p>
              <p>從節點右側的出口拖到另一個節點左側，就能接上下一步。選取連線後按 Delete 可刪除。</p>
              <p>訊息中有回覆按鈕時，腳本會停下等用戶點選；提問節點會等用戶輸入文字。</p>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
