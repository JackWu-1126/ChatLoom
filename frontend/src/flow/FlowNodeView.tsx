import { useEffect } from "react";
import { Handle, Node, NodeProps, Position, useUpdateNodeInternals } from "@xyflow/react";
import { KINDS, NodeData, outHandles, summary } from "./nodeTypes";

export type FlowNode = Node<NodeData>;

export default function FlowNodeView({ id, type, data, selected }: NodeProps<FlowNode>) {
  const handles = outHandles(type, data);
  const updateInternals = useUpdateNodeInternals();
  const handleKey = handles.map((h) => h.id).join("|");

  // Handles are derived from node data (buttons, rules), so React Flow must re-measure when they change.
  useEffect(() => updateInternals(id), [id, handleKey, updateInternals]);

  const body = summary(type, data);
  const links = type === "message" ? (data.buttons || []).filter((b) => b.url) : [];

  return (
    <div className={`fnode kind-${type}${selected ? " selected" : ""}`}>
      {type !== "start" && <Handle type="target" position={Position.Left} />}
      <div className="fnode-head">{KINDS[type]?.label ?? type}</div>
      {body && <div className="fnode-body">{body}</div>}
      {links.map((b, i) => (
        <div key={i} className="fnode-body">🔗 {b.label}</div>
      ))}
      {handles.length > 0 && (
        <div className="fnode-handles">
          {handles.map((h) => (
            <div key={h.id} className="fnode-out">
              {h.label}
              <Handle type="source" position={Position.Right} id={h.id} />
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
