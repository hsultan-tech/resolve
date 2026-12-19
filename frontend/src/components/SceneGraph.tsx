// The entity and evidence graph of one case.
//
// What is drawn, and where each part comes from:
//   entity plates      GET /entities/{id}           one per canonical entity
//   document nodes     entity.records               grouped by rule-match cluster
//   solid tree lines   membership in the entity
//   dashed amber link  entity.match_edges, decision "possible" (undecided pairs)
//   green link         graph edges of type "verified_link" (set by a verified run)
//   markers            the selected run's stored events (read) and proposal (cited)
//
// Layout is computed from the data; positions are animated between two real
// states of the API (for example two entities -> one after a verified merge).
// No intermediate state is invented: only positions and opacity are tweened.
import { RefObject, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { EntityOut, Graph, GraphEdge, MatchEdge, Reconciliation, RecordIn, RecordSummary } from "../api";
import { asNumber, pretty } from "./ui";

export interface SceneEntity {
  entity: EntityOut;
  facts: Reconciliation[];
  graph: Graph | null;
}

export type Selection =
  | { kind: "record"; id: number; start?: number; end?: number }
  | { kind: "pending" }
  | { kind: "entity"; id: number }
  | { kind: "pair"; a: number; b: number }
  | { kind: "link"; edge: GraphEdge }
  | null;

interface Props {
  scene: SceneEntity[];
  pending: RecordIn | null; // a document that is not in the database yet
  read: Map<number, number>; // record id -> times the selected run read it
  cited: Set<number>; // records quoted by the selected run's proposal
  conflicted: Set<number>; // records whose claim conflicts in the focused fact
  running: boolean;
  runLabel: string | null;
  selection: Selection;
  onSelect: (selection: Selection) => void;
}

// ------------------------------------------------------------------ layout --
export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
  o: number; // opacity
}
type Side = "L" | "R" | "C";
interface DocMeta {
  type: "doc";
  record: RecordSummary | null;
  pending: RecordIn | null;
  side: Side;
}
interface EntityMeta {
  type: "entity";
  entity: EntityOut;
  facts: Reconciliation[];
}
type Meta = DocMeta | EntityMeta;
interface Group {
  entityId: number;
  side: Side;
  trunkX: number;
  docKeys: string[];
}
interface Layout {
  boxes: Map<string, Box>;
  metas: Map<string, Meta>;
  groups: Group[];
  height: number;
}

const PLATE_H = 62;
const DOC_H = 42;
const PITCH = 48;
const TOP = 12;
const PLATE_GAP = 26; // between a plate and its first document

const docKey = (externalId: string, system: string) => `doc:${system}:${externalId}`;
const entityKey = (id: number) => `entity:${id}`;

/** Clusters of an entity's records joined by rule matches (union-find). */
function matchClusters(entity: EntityOut): RecordSummary[][] {
  const parent = new Map<number, number>(entity.records.map((r) => [r.id, r.id]));
  const find = (id: number): number => {
    let root = id;
    while (parent.get(root) !== root) root = parent.get(root) as number;
    return root;
  };
  for (const edge of entity.match_edges) {
    if (edge.decision !== "match" || !parent.has(edge.record_a) || !parent.has(edge.record_b)) continue;
    const [a, b] = [find(edge.record_a), find(edge.record_b)];
    if (a !== b) parent.set(Math.max(a, b), Math.min(a, b));
  }
  const clusters = new Map<number, RecordSummary[]>();
  for (const record of [...entity.records].sort((a, b) => a.id - b.id)) {
    const root = find(record.id);
    clusters.set(root, [...(clusters.get(root) ?? []), record]);
  }
  return [...clusters.values()];
}

function computeLayout(scene: SceneEntity[], pending: RecordIn | null, width: number): Layout {
  const boxes = new Map<string, Box>();
  const metas = new Map<string, Meta>();
  const groups: Group[] = [];

  const clusters = scene
    .flatMap((s) => matchClusters(s.entity).map((records) => ({ entityId: s.entity.id, records })))
    .sort((a, b) => (a.records[0]?.id ?? 0) - (b.records[0]?.id ?? 0));
  const twoColumns = clusters.length > 1;
  const padX = 20;
  const channel = Math.max(64, width * 0.14);
  const colW = Math.max(150, Math.min(262, twoColumns ? (width - 2 * padX - channel) / 2 - 22 : 280));
  // Two plates side by side leave room between them for the pair label.
  const plateW = Math.max(150, Math.min(colW + 22, 270, twoColumns ? (width - 2 * padX - 156) / 2 : 270));
  const sideOf = (index: number): Side => (!twoColumns ? "C" : index === 0 ? "L" : "R");
  const docX = (side: Side) => (side === "L" ? padX + 22 : side === "R" ? width - padX - 22 - colW : (width - colW) / 2 + 11);
  const trunkX = (side: Side) => (side === "R" ? width - padX - 8 : docX(side) - 14);

  const sidesOfEntity = new Map<number, Set<Side>>();
  clusters.forEach((cluster, index) => {
    const sides = sidesOfEntity.get(cluster.entityId) ?? new Set<Side>();
    sides.add(sideOf(index));
    sidesOfEntity.set(cluster.entityId, sides);
  });

  // Plates. An entity whose clusters sit on both sides is centred above them.
  const cursor: Record<Side, number> = { L: TOP, R: TOP, C: TOP };
  const spanning = scene.filter((s) => (sidesOfEntity.get(s.entity.id)?.size ?? 0) > 1);
  for (const s of spanning) {
    boxes.set(entityKey(s.entity.id), { x: (width - plateW) / 2, y: TOP, w: plateW, h: PLATE_H, o: 1 });
    cursor.L = cursor.R = TOP + PLATE_H + PLATE_GAP;
  }
  const placed = new Set(spanning.map((s) => s.entity.id));
  clusters.forEach((cluster, index) => {
    const side = sideOf(index);
    if (!placed.has(cluster.entityId)) {
      placed.add(cluster.entityId);
      const x = side === "L" ? padX : side === "R" ? width - padX - plateW : (width - plateW) / 2;
      boxes.set(entityKey(cluster.entityId), { x, y: cursor[side], w: plateW, h: PLATE_H, o: 1 });
      cursor[side] += PLATE_H + PLATE_GAP;
    }
    const keys: string[] = [];
    for (const record of cluster.records) {
      const key = docKey(record.external_id, record.source_system);
      boxes.set(key, { x: docX(side), y: cursor[side], w: colW, h: DOC_H, o: 1 });
      metas.set(key, { type: "doc", record, pending: null, side });
      keys.push(key);
      cursor[side] += PITCH;
    }
    cursor[side] += 10;
    groups.push({ entityId: cluster.entityId, side, trunkX: trunkX(side), docKeys: keys });
  });
  for (const s of scene) metas.set(entityKey(s.entity.id), { type: "entity", entity: s.entity, facts: s.facts });

  let bottom = Math.max(cursor.L, cursor.R, cursor.C);
  if (pending) {
    const key = docKey(pending.external_id, pending.source_system);
    if (!boxes.has(key)) {
      boxes.set(key, { x: (width - colW) / 2, y: bottom + 24, w: colW, h: DOC_H, o: 1 });
      metas.set(key, { type: "doc", record: null, pending, side: "C" });
      bottom += 24 + DOC_H + 8;
    }
  }
  return { boxes, metas, groups, height: bottom + 4 };
}

// --------------------------------------------------------------- animation --
const ease = (t: number) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
const mix = (a: number, b: number, t: number) => a + (b - a) * t;

/** Tween boxes from what is on screen to `target`. A key that disappears glides to `exitTo(key)` and fades. */
export function useTween(target: Map<string, Box>, exitTo: (key: string) => Box | null, ms = 780): Map<string, Box> {
  const [frame, setFrame] = useState<Map<string, Box>>(new Map());
  const shown = useRef<Map<string, Box>>(new Map());
  const exit = useRef(exitTo);
  exit.current = exitTo;
  const signature = JSON.stringify([...target.entries()]);

  useLayoutEffect(() => {
    const from = new Map(shown.current);
    const to = new Map<string, Box>();
    const leaving = new Set<string>();
    for (const [key, box] of target) {
      to.set(key, box);
      if (!from.has(key)) from.set(key, { ...box, y: box.y + 8, o: 0 });
    }
    for (const [key, box] of [...from]) {
      if (target.has(key)) continue;
      const destination = box.o > 0.02 ? exit.current(key) : null;
      if (destination) {
        to.set(key, { ...destination, o: 0 });
        leaving.add(key);
      } else from.delete(key);
    }
    const still = from.size === 0 || window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const start = performance.now();
    let raf = 0;
    const step = (now: number) => {
      const t = still ? 1 : Math.min(1, (now - start) / ms);
      const e = ease(t);
      const next = new Map<string, Box>();
      for (const [key, b] of to) {
        if (t >= 1 && leaving.has(key)) continue;
        const a = from.get(key) ?? b;
        next.set(key, { x: mix(a.x, b.x, e), y: mix(a.y, b.y, e), w: mix(a.w, b.w, e), h: mix(a.h, b.h, e), o: mix(a.o, b.o, e) });
      }
      shown.current = next;
      setFrame(next);
      if (t < 1) raf = requestAnimationFrame(step);
    };
    step(start);
    return () => cancelAnimationFrame(raf);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature, ms]);

  return frame;
}

function useWidth(): [RefObject<HTMLDivElement>, number] {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return;
    const measure = () => setWidth(Math.round(element.clientWidth));
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

// ---------------------------------------------------------------- the graph --
export function SceneGraph(props: Props) {
  const { scene, pending, selection, onSelect } = props;
  const [ref, width] = useWidth();
  const layout = useMemo(() => computeLayout(scene, pending, Math.max(width, 460)), [scene, pending, width]);

  // Remember what left the scene, so it can glide to where its records went.
  const metaCache = useRef(new Map<string, Meta>());
  const recordsOf = useRef(new Map<number, number[]>());
  for (const [key, meta] of layout.metas) metaCache.current.set(key, meta);
  useEffect(() => {
    for (const s of scene) recordsOf.current.set(s.entity.id, s.entity.records.map((r) => r.id));
  }, [scene]);
  const exitTo = (key: string): Box | null => {
    if (!key.startsWith("entity:")) return null;
    const old = recordsOf.current.get(Number(key.slice(7))) ?? [];
    const heir = scene.find((s) => s.entity.records.some((r) => old.includes(r.id)));
    return heir ? (layout.boxes.get(entityKey(heir.entity.id)) ?? null) : null;
  };
  const frame = useTween(layout.boxes, exitTo);

  // Cross links between entities, counted from the stored pair decisions.
  const pairLinks = useMemo(() => crossLinks(scene), [scene]);
  const verified = useMemo(() => verifiedLinks(scene), [scene]);
  const keyOfRecord = useMemo(() => {
    const map = new Map<number, string>();
    for (const s of scene) for (const r of s.entity.records) map.set(r.id, docKey(r.external_id, r.source_system));
    return map;
  }, [scene]);

  if (width === 0) return <div ref={ref} className="sg" />;

  return (
    <div ref={ref} className={`sg${props.running ? " sg-running" : ""}`} style={{ height: layout.height }}>
      <svg className="sg-edges" width={width} height={layout.height} aria-hidden="true">
        {layout.groups.map((group) => {
          const plate = frame.get(entityKey(group.entityId));
          const docs = group.docKeys.map((k) => frame.get(k)).filter((b): b is Box => !!b);
          if (!plate || docs.length === 0) return null;
          return <path key={group.docKeys[0]} className="sg-tree" d={treePath(plate, docs, group)} />;
        })}
        {pairLinks.map((link) => {
          const a = frame.get(entityKey(link.a));
          const b = frame.get(entityKey(link.b));
          if (!a || !b || !layout.boxes.has(entityKey(link.a)) || !layout.boxes.has(entityKey(link.b))) return null;
          const [p, q] = joinPlates(a, b);
          return <path key={`${link.a}:${link.b}:${link.decision}`} className={`sg-pair sg-${link.decision}`} d={`M ${p.x} ${p.y} L ${q.x} ${q.y}`} />;
        })}
        {verified.map((edge) => {
          const ka = keyOfRecord.get(asNumber(edge.data.record_a) ?? -1);
          const kb = keyOfRecord.get(asNumber(edge.data.record_b) ?? -1);
          const a = ka ? frame.get(ka) : undefined;
          const b = kb ? frame.get(kb) : undefined;
          if (!a || !b) return null;
          const d = linkPath(a, b);
          return (
            <g key={`${edge.source}:${edge.target}`}>
              <path className="sg-verified" d={d} pathLength={1} />
              <path className="sg-hit" d={d} onClick={() => onSelect({ kind: "link", edge })} />
            </g>
          );
        })}
      </svg>

      {pairLinks.map((link) => {
        const a = frame.get(entityKey(link.a));
        const b = frame.get(entityKey(link.b));
        if (!a || !b || !layout.boxes.has(entityKey(link.a)) || !layout.boxes.has(entityKey(link.b))) return null;
        const [p, q] = joinPlates(a, b);
        const active = selection?.kind === "pair" && selection.a === link.a && selection.b === link.b;
        return (
          <button
            key={`${link.a}:${link.b}:${link.decision}`}
            className={`sg-pairchip sg-${link.decision}${active ? " selected" : ""}`}
            style={{ left: (p.x + q.x) / 2, top: (p.y + q.y) / 2, opacity: Math.min(a.o, b.o) }}
            onClick={() => onSelect({ kind: "pair", a: link.a, b: link.b })}
            title="Show the stored pair scores"
          >
            <span>{link.decision === "possible" ? "Same business?" : "Must not merge"}</span>
            <span className="sg-pairsub">
              {link.count} record pair{link.count === 1 ? "" : "s"} {link.decision === "possible" ? "undecided" : "in conflict"}
            </span>
          </button>
        );
      })}

      {verified.map((edge) => {
        const ka = keyOfRecord.get(asNumber(edge.data.record_a) ?? -1);
        const kb = keyOfRecord.get(asNumber(edge.data.record_b) ?? -1);
        const a = ka ? frame.get(ka) : undefined;
        const b = kb ? frame.get(kb) : undefined;
        if (!a || !b) return null;
        const mid = linkMid(a, b);
        const run = asNumber(edge.data.investigation_id);
        const active = selection?.kind === "link" && selection.edge.source === edge.source && selection.edge.target === edge.target;
        return (
          <button
            key={`${edge.source}:${edge.target}`}
            className={`sg-linkchip${active ? " selected" : ""}`}
            style={{ left: mid.x, top: mid.y }}
            onClick={() => onSelect({ kind: "link", edge })}
            title="A link established by a verified investigation"
          >
            verified{run !== null ? ` · run #${run}` : ""}
          </button>
        );
      })}

      {[...frame.entries()].map(([key, box]) => {
        const meta = layout.metas.get(key) ?? metaCache.current.get(key);
        if (!meta) return null;
        const style = { transform: `translate(${box.x}px, ${box.y}px)`, width: box.w, height: box.h, opacity: box.o };
        const leaving = !layout.boxes.has(key);
        if (meta.type === "entity") {
          const { entity, facts } = meta;
          const active = selection?.kind === "entity" && selection.id === entity.id;
          return (
            <button
              key={key}
              className={`sg-node sg-plate${active ? " selected" : ""}${leaving ? " leaving" : ""}`}
              style={style}
              disabled={leaving}
              onClick={() => onSelect({ kind: "entity", id: entity.id })}
            >
              <span className="sg-plate-top">
                <span className="sg-plate-id">Entity {entity.id}</span>
                <span>
                  {entity.records.length} document{entity.records.length === 1 ? "" : "s"}
                </span>
              </span>
              <span className="sg-plate-name">{entity.canonical_name ?? "(no name extracted)"}</span>
              <span className="sg-plate-facts">{factSummary(facts)}</span>
            </button>
          );
        }
        const record = meta.record;
        const source = record?.source_type ?? meta.pending?.source_type ?? "";
        const date = record?.document_date ?? meta.pending?.document_date ?? "";
        const system = record?.source_system ?? meta.pending?.source_system ?? "";
        const active = record ? selection?.kind === "record" && selection.id === record.id : selection?.kind === "pending";
        const reads = record ? (props.read.get(record.id) ?? 0) : 0;
        const isCited = record ? props.cited.has(record.id) : false;
        const isConflict = record ? props.conflicted.has(record.id) : false;
        return (
          <button
            key={key}
            className={`sg-node sg-doc${active ? " selected" : ""}${record ? "" : " pending"}${isCited ? " cited" : ""}${isConflict ? " conflict" : ""}`}
            style={style}
            onClick={() => onSelect(record ? { kind: "record", id: record.id } : { kind: "pending" })}
          >
            <SourceGlyph type={source} />
            <span className="sg-doc-main">
              <span className="sg-doc-title">{pretty(source)}</span>
              <span className="sg-doc-sub">
                {record ? `#${record.id}` : "not ingested"} · {system} · {date}
              </span>
            </span>
            <span className="sg-marks">
              {isCited && (
                <span className="mk mk-cited" title={`Quoted in the proposal of ${props.runLabel ?? "the selected run"}`}>
                  cited
                </span>
              )}
              {isConflict && (
                <span className="mk mk-conflict" title="This document's claim conflicts with another source">
                  conflict
                </span>
              )}
              {reads > 0 && !isCited && (
                <span className="mk mk-read" title={`Read ${reads}× by ${props.runLabel ?? "the selected run"}`}>
                  read
                </span>
              )}
            </span>
          </button>
        );
      })}
    </div>
  );
}

// ------------------------------------------------------------------- edges --
function treePath(plate: Box, docs: Box[], group: Group): string {
  const bottom = plate.y + plate.h;
  const tx = group.trunkX;
  const ax = Math.max(plate.x + 12, Math.min(plate.x + plate.w - 12, tx));
  const mids = docs.map((d) => d.y + d.h / 2);
  const end = Math.max(...mids);
  const busY = bottom + 14;
  let d: string;
  if (Math.abs(ax - tx) < 1) d = `M ${tx} ${bottom} V ${end}`;
  else {
    const dir = tx < ax ? -1 : 1;
    const r = Math.min(7, Math.abs(tx - ax) / 2);
    d = `M ${ax} ${bottom} V ${busY - r} Q ${ax} ${busY} ${ax + dir * r} ${busY} H ${tx - dir * r} Q ${tx} ${busY} ${tx} ${busY + r} V ${end}`;
  }
  docs.forEach((doc, i) => {
    const edge = group.side === "R" ? doc.x + doc.w : doc.x;
    d += ` M ${tx} ${mids[i]} H ${edge}`;
  });
  return d;
}

const point = (x: number, y: number) => ({ x, y });

/** The facing edge midpoints of two plates. */
function joinPlates(a: Box, b: Box): [{ x: number; y: number }, { x: number; y: number }] {
  const [left, right] = a.x <= b.x ? [a, b] : [b, a];
  if (right.x >= left.x + left.w) return [point(left.x + left.w, left.y + left.h / 2), point(right.x, right.y + right.h / 2)];
  const [top, low] = a.y <= b.y ? [a, b] : [b, a];
  return [point(top.x + top.w / 2, top.y + top.h), point(low.x + low.w / 2, low.y)];
}

function linkEnds(a: Box, b: Box) {
  const [left, right] = a.x <= b.x ? [a, b] : [b, a];
  const apart = right.x >= left.x + left.w;
  return apart
    ? { p: point(left.x + left.w, left.y + left.h / 2), q: point(right.x, right.y + right.h / 2), apart }
    : { p: point(left.x + left.w, left.y + left.h / 2), q: point(right.x + right.w, right.y + right.h / 2), apart };
}
function linkPath(a: Box, b: Box): string {
  const { p, q, apart } = linkEnds(a, b);
  if (apart) {
    const mid = (p.x + q.x) / 2;
    return `M ${p.x} ${p.y} C ${mid} ${p.y}, ${mid} ${q.y}, ${q.x} ${q.y}`;
  }
  const bulge = p.x + 34; // both in one column: an arc on the right
  return `M ${p.x} ${p.y} C ${bulge} ${p.y}, ${bulge} ${q.y}, ${q.x} ${q.y}`;
}
function linkMid(a: Box, b: Box) {
  const { p, q, apart } = linkEnds(a, b);
  return apart ? point((p.x + q.x) / 2, (p.y + q.y) / 2) : point(p.x + 26, (p.y + q.y) / 2);
}

interface PairLink {
  a: number;
  b: number;
  decision: string;
  count: number;
  edges: MatchEdge[];
}

/** Undecided or conflicting record pairs between two entities of the scene. */
export function crossLinks(scene: SceneEntity[]): PairLink[] {
  const owner = new Map<number, number>();
  for (const s of scene) for (const r of s.entity.records) owner.set(r.id, s.entity.id);
  const links = new Map<string, PairLink>();
  const seen = new Set<string>();
  for (const s of scene) {
    for (const edge of s.entity.match_edges) {
      const [ea, eb] = [owner.get(edge.record_a), owner.get(edge.record_b)];
      if (ea === undefined || eb === undefined || ea === eb) continue;
      if (edge.decision !== "possible" && edge.decision !== "conflict") continue;
      const pair = `${Math.min(edge.record_a, edge.record_b)}:${Math.max(edge.record_a, edge.record_b)}`;
      if (seen.has(pair)) continue; // both entities list the same pair
      seen.add(pair);
      const [a, b] = [Math.min(ea, eb), Math.max(ea, eb)];
      const key = `${a}:${b}:${edge.decision}`;
      const link = links.get(key) ?? { a, b, decision: edge.decision, count: 0, edges: [] };
      link.count += 1;
      link.edges.push(edge);
      links.set(key, link);
    }
  }
  return [...links.values()];
}

export function verifiedLinks(scene: SceneEntity[]): GraphEdge[] {
  const seen = new Set<string>();
  const out: GraphEdge[] = [];
  for (const s of scene) {
    for (const edge of s.graph?.edges ?? []) {
      if (edge.type !== "verified_link") continue;
      const key = [edge.source, edge.target].sort().join("|");
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(edge);
    }
  }
  return out;
}

function factSummary(facts: Reconciliation[]): string {
  if (facts.length === 0) return "no facts extracted";
  const counts = new Map<string, number>();
  for (const fact of facts) counts.set(fact.status, (counts.get(fact.status) ?? 0) + 1);
  const order = ["RESOLVED", "UNRESOLVED", "INSUFFICIENT_EVIDENCE"];
  return [...counts.entries()]
    .sort((a, b) => order.indexOf(a[0]) - order.indexOf(b[0]))
    .map(([status, n]) => `${n} ${status.replace(/_/g, " ").toLowerCase()}`)
    .join(" · ");
}

// ----------------------------------------------------------- source glyphs --
/** One small mark per source type, so document kinds can be told apart at a glance. */
export function SourceGlyph({ type }: { type: string }) {
  const common = { fill: "none", stroke: "currentColor", strokeWidth: 1.3, strokeLinecap: "round" as const, strokeLinejoin: "round" as const };
  let shape: JSX.Element;
  switch (type) {
    case "registry": // a seal
      shape = (
        <g {...common}>
          <circle cx="8" cy="7" r="4.2" />
          <path d="M5.6 10.6 4.8 14.5 8 12.9l3.2 1.6-.8-3.9" />
          <circle cx="8" cy="7" r="1.3" />
        </g>
      );
      break;
    case "bank_statement": // a bank front
      shape = (
        <g {...common}>
          <path d="M2 6.2 8 2.5l6 3.7M3 13.5h10M4.3 6.8v5M8 6.8v5M11.7 6.8v5" />
        </g>
      );
      break;
    case "application": // a filled-in form
      shape = (
        <g {...common}>
          <rect x="3" y="2.5" width="10" height="11.5" rx="1.2" />
          <path d="M6 2.5v-1h4v1M5.6 6.5h4.8M5.6 9h4.8M5.6 11.5h2.6" />
        </g>
      );
      break;
    case "tax_transcript": // a ledger with a percent
      shape = (
        <g {...common}>
          <path d="M3.5 14V2.5h9V14l-1.5-1-1.5 1-1.5-1-1.5 1-1.5-1z" />
          <path d="M6.2 9.6l3.6-4.2" />
          <circle cx="6.4" cy="5.8" r=".7" />
          <circle cx="9.6" cy="9.2" r=".7" />
        </g>
      );
      break;
    case "directory": // a listing
      shape = (
        <g {...common}>
          <path d="M5.5 4h8M5.5 8h8M5.5 12h8" />
          <circle cx="2.8" cy="4" r=".6" />
          <circle cx="2.8" cy="8" r=".6" />
          <circle cx="2.8" cy="12" r=".6" />
        </g>
      );
      break;
    case "court_record": // scales
      shape = (
        <g {...common}>
          <path d="M8 2.5v11M5 13.5h6M3 5h10M3 5 1.6 9a1.6 1.6 0 0 0 2.8 0zM13 5l-1.4 4a1.6 1.6 0 0 0 2.8 0z" />
        </g>
      );
      break;
    case "correspondence": // an envelope
      shape = (
        <g {...common}>
          <rect x="2" y="3.5" width="12" height="9" rx="1.2" />
          <path d="m2.5 4.5 5.5 4 5.5-4" />
        </g>
      );
      break;
    default: // a plain sheet
      shape = (
        <g {...common}>
          <path d="M4 2h5.5L12.5 5v9H4zM9.5 2v3h3" />
        </g>
      );
  }
  return (
    <svg className="glyph" width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
      {shape}
    </svg>
  );
}
