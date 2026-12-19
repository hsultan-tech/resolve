// The evidence graph of one entity, drawn with plain SVG.
//
// Layout is three fixed columns, so it is easy to predict and to change:
//
//   other entities        this entity's records          values (one per fact)
//   [entity] ------------ [record] --------------------- [value]
//                         [record]  (record-to-record edges are arcs on the
//                         [record]   left side of the records column)
//
// Edge types: match / possible / conflict (pair scores), verified_link
// (established by a verified investigation), asserts (a claim: this record
// states this value, with its exact quote).
import { useMemo, useState } from "react";
import { Graph, GraphEdge, GraphNode } from "../api";
import { asNumber, asString, Json, truncate } from "./ui";

const ROW = 52; // vertical distance between nodes of one column
const BOX_H = 38;
const COLUMN = {
  entity: { x: 10, width: 210 },
  record: { x: 360, width: 200 },
  value: { x: 720, width: 250 },
} as const;
const WIDTH = 980;
const PAD = 16;

type Column = keyof typeof COLUMN;
interface Placed {
  node: GraphNode;
  column: Column;
  x: number;
  y: number; // top of the box
  width: number;
}

function columnOf(node: GraphNode): Column {
  return node.type === "entity" ? "entity" : node.type === "value" ? "value" : "record";
}

/** Give every node a position. Each column is centred vertically. */
function layout(graph: Graph): { placed: Map<string, Placed>; height: number } {
  const columns: Record<Column, GraphNode[]> = { entity: [], record: [], value: [] };
  for (const node of graph.nodes) columns[columnOf(node)].push(node);
  const tallest = Math.max(1, ...Object.values(columns).map((c) => c.length));
  const height = tallest * ROW + 2 * PAD;
  const placed = new Map<string, Placed>();
  for (const column of Object.keys(columns) as Column[]) {
    const nodes = columns[column];
    const top = (height - nodes.length * ROW) / 2 + (ROW - BOX_H) / 2;
    nodes.forEach((node, i) => {
      placed.set(node.id, { node, column, x: COLUMN[column].x, y: top + i * ROW, width: COLUMN[column].width });
    });
  }
  return { placed, height };
}

/** The SVG path of an edge. `nth` separates several edges between the same two nodes. */
function edgePath(a: Placed, b: Placed, nth: number): string {
  const midY = (p: Placed) => p.y + BOX_H / 2;
  if (a.column === "record" && b.column === "record") {
    // an arc that bulges to the left; longer edges bulge further
    const x = a.x;
    const bulge = 26 + (Math.abs(a.y - b.y) / ROW) * 16 + nth * 14;
    return `M ${x} ${midY(a)} C ${x - bulge} ${midY(a)}, ${x - bulge} ${midY(b)}, ${x} ${midY(b)}`;
  }
  const [left, right] = a.x < b.x ? [a, b] : [b, a];
  const offset = nth * 6;
  return `M ${left.x + left.width} ${midY(left) + offset} L ${right.x} ${midY(right) + offset}`;
}

function edgeClass(edge: GraphEdge): string {
  if (edge.type === "asserts") return `edge edge-asserts edge-${asString(edge.data.role) ?? "supporting"}`;
  return `edge edge-${edge.type}`;
}

type Selection = { kind: "node"; node: GraphNode } | { kind: "edge"; edge: GraphEdge } | null;

interface Props {
  graph: Graph;
  onShowSource: (recordId: number, start?: number, end?: number) => void;
}

export function EvidenceGraph({ graph, onShowSource }: Props) {
  const { placed, height } = useMemo(() => layout(graph), [graph]);
  const [selection, setSelection] = useState<Selection>(null);

  // Count edges per node pair so parallel edges do not sit on top of each other.
  const seen = new Map<string, number>();
  const edges = graph.edges.flatMap((edge, index) => {
    const a = placed.get(edge.source);
    const b = placed.get(edge.target);
    if (!a || !b) return [];
    const pair = [edge.source, edge.target].sort().join("|");
    const nth = edge.type === "asserts" ? 0 : (seen.get(pair) ?? 0);
    if (edge.type !== "asserts") seen.set(pair, nth + 1);
    return [{ edge, index, d: edgePath(a, b, nth) }];
  });

  return (
    <div className="graph">
      <Legend />
      <svg viewBox={`0 0 ${WIDTH} ${height}`} width="100%" role="img" aria-label="Evidence graph">
        {edges.map(({ edge, index, d }) => {
          const selected = selection?.kind === "edge" && selection.edge === edge;
          return (
            <g key={index} onClick={() => setSelection({ kind: "edge", edge })} className="edge-group">
              <path d={d} className={edgeClass(edge) + (selected ? " selected" : "")} />
              {/* a wide invisible stroke on top makes the thin line easy to click */}
              <path d={d} className="edge-hit" />
            </g>
          );
        })}
        {[...placed.values()].map((p) => {
          const selected = selection?.kind === "node" && selection.node === p.node;
          return (
            <g
              key={p.node.id}
              transform={`translate(${p.x} ${p.y})`}
              className={`node node-${p.node.type} ${nodeTone(p.node)}${selected ? " selected" : ""}`}
              onClick={() => setSelection({ kind: "node", node: p.node })}
            >
              <rect width={p.width} height={BOX_H} rx={3} />
              <text x={8} y={15} className="node-title">
                {truncate(nodeTitle(p.node), Math.floor(p.width / 6.6))}
              </text>
              <text x={8} y={30} className="node-sub">
                {truncate(nodeSubtitle(p.node), Math.floor(p.width / 6))}
              </text>
            </g>
          );
        })}
      </svg>
      <SelectionPanel selection={selection} onShowSource={onShowSource} />
    </div>
  );
}

function nodeTitle(node: GraphNode): string {
  if (node.type === "record") return `record ${asNumber(node.data.id) ?? ""} · ${asString(node.data.source_type) ?? ""}`;
  if (node.type === "entity") return `entity ${asNumber(node.data.entity_id) ?? ""}`;
  return node.label;
}

function nodeSubtitle(node: GraphNode): string {
  if (node.type === "record") return asString(node.data.document_date) ?? "";
  if (node.type === "entity") return node.label;
  // A value node shows the published value only when the verdict is RESOLVED.
  const status = asString(node.data.status) ?? "";
  return status === "RESOLVED" ? (asString(node.data.resolved_value) ?? "") : status.replace(/_/g, " ");
}

function nodeTone(node: GraphNode): string {
  if (node.type !== "value") return "";
  const status = asString(node.data.status);
  return status === "RESOLVED" ? "tone-good" : status === "UNRESOLVED" ? "tone-warn" : "tone-muted";
}

function Legend() {
  const items: [string, string][] = [
    ["edge-match", "match (rules merged these)"],
    ["edge-possible", "possible (undecided)"],
    ["edge-conflict", "conflict (must not merge)"],
    ["edge-verified_link", "verified link (investigation)"],
    ["edge-asserts edge-supporting", "claim supporting the verdict"],
    ["edge-asserts edge-conflicting", "claim conflicting with it"],
  ];
  return (
    <ul className="legend">
      {items.map(([className, label]) => (
        <li key={label}>
          <svg width="34" height="10" aria-hidden="true">
            <path d="M 1 5 L 33 5" className={`edge ${className}`} />
          </svg>
          {label}
        </li>
      ))}
    </ul>
  );
}

function SelectionPanel({ selection, onShowSource }: { selection: Selection; onShowSource: Props["onShowSource"] }) {
  if (!selection) return <p className="quiet">Select a node or an edge to see the stored data behind it.</p>;

  if (selection.kind === "node") {
    const { node } = selection;
    const recordId = node.type === "record" ? asNumber(node.data.id) : null;
    const entityId = node.type === "entity" ? asNumber(node.data.entity_id) : null;
    return (
      <div className="selection">
        <h4>
          {node.type} node <code>{node.id}</code>
        </h4>
        {recordId !== null && <button onClick={() => onShowSource(recordId)}>Show source document</button>}
        {entityId !== null && <a href={`#/entities/${entityId}`}>Open entity {entityId}</a>}
        <Json value={node.data} />
      </div>
    );
  }

  const { edge } = selection;
  const investigationId = asNumber(edge.data.investigation_id);
  const claimRecord = edge.type === "asserts" ? Number(edge.source.replace("record:", "")) : null;
  const start = asNumber(edge.data.span_start);
  const end = asNumber(edge.data.span_end);
  return (
    <div className="selection">
      <h4>
        <code>{edge.type}</code> edge: <code>{edge.source}</code> → <code>{edge.target}</code>
      </h4>
      {claimRecord !== null && start !== null && end !== null && (
        <button onClick={() => onShowSource(claimRecord, start, end)}>Show the quoted span in its source</button>
      )}
      {investigationId !== null && <a href={`#/investigations/${investigationId}`}>Open investigation #{investigationId}</a>}
      <Json value={edge.data} />
    </div>
  );
}
