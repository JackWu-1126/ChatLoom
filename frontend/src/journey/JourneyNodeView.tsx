import { useEffect } from "react";
import { Handle, Node, NodeProps, Position, useUpdateNodeInternals } from "@xyflow/react";
import { JKINDS, JourneyData, jOutHandles, jSummary } from "./journeyTypes";

export type JourneyNode = Node<JourneyData>;

export default function JourneyNodeView({ id, type, data, selected }: NodeProps<JourneyNode>) {
  const handles = jOutHandles(type, data);
  const updateInternals = useUpdateNodeInternals();
  const handleKey = handles.map((h) => h.id).join("|");
  useEffect(() => updateInternals(id), [id, handleKey, updateInternals]);

  const s = data.__stats || {};
  const chips: string[] = [];
  if (s.enter) chips.push(`進入 ${s.enter}`);
  if (s.waiting) chips.push(`等待中 ${s.waiting}`);
  if (s.send) chips.push(`送出 ${s.send}`);
  if (s.fail) chips.push(`失敗 ${s.fail}`);
  if (s.click) chips.push(`點擊 ${s.click}`);
  if (s.convert) chips.push(`轉換 ${s.convert}`);
  if (s.exit) chips.push(`離開 ${s.exit}`);

  return (
    <div className={`fnode jkind-${type}${selected ? " selected" : ""}`}>
      {type !== "trigger" && <Handle type="target" position={Position.Left} />}
      <div className="fnode-head">{JKINDS[type]?.icon} {JKINDS[type]?.label ?? type}</div>
      <div className="fnode-body">{jSummary(type, data)}</div>
      {chips.length > 0 && <div className="fnode-stats">{chips.map((c) => <span key={c}>{c}</span>)}</div>}
      <div className="fnode-handles">
        {handles.map((h) => (
          <div key={h.id} className="fnode-out">
            {h.label}
            <Handle type="source" position={Position.Right} id={h.id} />
          </div>
        ))}
      </div>
    </div>
  );
}
