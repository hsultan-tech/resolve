// The evidence canvas of the guided investigation.
//
// Each identity is a cluster: one plate and the documents it holds, joined by
// drawn threads. Everything placed here comes from the scene the API returned;
// the canvas only decides where things sit and tweens between two API states.
// When a verified merge removes an identity, its plate travels into the one
// that now holds its documents. It never draws a merge the API did not return.
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { RecordIn, RecordSummary } from "../api";
import { Box, SceneEntity, SourceGlyph, useTween } from "./SceneGraph";
import { Face } from "./storyModel";
import { pretty } from "./ui";

export type Pick = { kind: "record"; id: number } | { kind: "ghost" } | { kind: "entity"; id: number } | null;

export interface Bond {
  label: string;
  tone: "open" | "active" | "proposed" | "accepted" | "declined";
}

interface Props {
  scene: SceneEntity[];
  faces: Map<number, Face>;
  ghost: RecordIn | null; // offered by the scenario, not in the database
  fresh: { system: string; externalId: string } | null; // the document that arrived after the first look
  reading: number | null;
  read: Set<number>;
  cited: Set<number>;
  mention: { recordId: number; entityId: number } | null; // a quoted passage names an identifier of that identity
  bond: Bond | null;
  verifiedRun: number | null;
  celebrate: boolean; // a merge was applied while this page was open
  pick: Pick;
  onPick: (pick: Pick) => void;
  inset: { top: number; right: number; bottom: number; left: number };
}

const DOC_H = 40;
const docKey = (system: string, externalId: string) => `doc:${system}:${externalId}`;
const entityKey = (id: number) => `entity:${id}`;
const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));

interface DocMeta {
  key: string;
  record: RecordSummary | null; // null: the ghost
  owner: string | null;
  above: boolean;
}

interface Layout {
  boxes: Map<string, Box>;
  docs: DocMeta[];
}

function computeLayout(scene: SceneEntity[], ghost: RecordIn | null, fresh: Props["fresh"], width: number, height: number, inset: Props["inset"]): Layout {
  const boxes = new Map<string, Box>();
  const docs: DocMeta[] = [];
  if (width === 0 || height === 0) return { boxes, docs };
  const x0 = inset.left;
  const gw = Math.max(320, width - inset.left - inset.right);
  const y0 = inset.top;
  const gh = Math.max(260, height - inset.top - inset.bottom);
  const cy = y0 + gh / 2;
  const n = scene.length;
  const solo = n === 1;
  const plateH = solo ? 96 : 84;
  const plateW = solo ? clamp(gw * 0.56, 340, 460) : clamp(gw / n - (n === 2 ? 96 : 50), 200, 304);
  const rise = clamp((gh - plateH) / 2 - DOC_H - 6, 44, 118);

  scene.forEach((s, index) => {
    // Two identities sit apart, slightly out of line, so neither reads as the "main" one.
    const share = solo ? 0.5 : n === 2 ? (index === 0 ? 0.2 : 0.8) : (index + 0.5) / n;
    const ex = x0 + gw * share;
    const ey = cy + (solo ? 0 : index % 2 === 0 ? -9 : 9);
    boxes.set(entityKey(s.entity.id), { x: ex, y: ey, w: plateW, h: plateH, o: 1 });

    const side = solo ? 0 : ex < x0 + gw / 2 ? -1 : 1;
    const isFresh = (r: RecordSummary) => fresh !== null && r.external_id === fresh.externalId && r.source_system === fresh.system;
    // The newest arrival goes last, so it lands on the inner side of the lower row.
    const records = [...s.entity.records].sort((a, b) => Number(isFresh(a)) - Number(isFresh(b)) || a.id - b.id);
    const upper = records.slice(0, Math.ceil(records.length / 2));
    const lower = records.slice(upper.length);
    const span = solo ? gw - 150 : plateW + 96;
    const place = (row: RecordSummary[], above: boolean) => {
      const ordered = !above && side === 1 ? [...row].reverse() : row;
      const step = ordered.length > 1 ? Math.min(solo ? 196 : 176, span / (ordered.length - 1)) : 0;
      ordered.forEach((record, i) => {
        const lone = ordered.length === 1 ? side * plateW * 0.2 : 0;
        const dx = (i - (ordered.length - 1) / 2) * step + lone;
        const drift = (i + (above ? 0 : 1)) % 2 === 0 ? 0 : 16; // alternate heights: clusters, not rows
        const dy = plateH / 2 + rise + drift;
        const key = docKey(record.source_system, record.external_id);
        boxes.set(key, { x: ex + dx, y: ey + (above ? -dy : dy), w: 0, h: DOC_H, o: 1 });
        docs.push({ key, record, owner: entityKey(s.entity.id), above });
      });
    };
    place(upper, true);
    place(lower, false);
  });

  if (ghost) {
    const key = docKey(ghost.source_system, ghost.external_id);
    if (!boxes.has(key)) {
      boxes.set(key, { x: x0 + gw / 2, y: cy + plateH / 2 + rise + 10, w: 0, h: DOC_H, o: 1 });
      docs.push({ key, record: null, owner: null, above: false });
    }
  }
  return { boxes, docs };
}

function useSize() {
  const ref = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return;
    const measure = () => setSize({ w: Math.round(element.clientWidth), h: Math.round(element.clientHeight) });
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return [ref, size] as const;
}

// --------------------------------------------------------------- geometry --
/** Where a thread leaves a plate towards a point: on the flat part of its near edge. */
function plateAnchor(plate: Box, towardX: number, towardY: number) {
  const reach = Math.max(0, plate.w / 2 - plate.h / 2 - 4);
  return { x: clamp(plate.x + (towardX - plate.x) * 0.5, plate.x - reach, plate.x + reach), y: plate.y + (towardY < plate.y ? -plate.h / 2 : plate.h / 2) };
}

function thread(plate: Box, doc: Box) {
  const a = plateAnchor(plate, doc.x, doc.y);
  const b = { x: doc.x, y: doc.y + (doc.y < plate.y ? DOC_H / 2 : -DOC_H / 2) };
  const pull = (b.y - a.y) * 0.6;
  const sway = (b.x - a.x) * 0.12;
  return { a, b, d: `M${a.x},${a.y} C${a.x + sway},${a.y + pull} ${b.x - sway},${b.y - pull} ${b.x},${b.y}` };
}

// ------------------------------------------------------------------ canvas --
export function StoryCanvas(props: Props) {
  const { scene, faces, ghost, fresh, pick, onPick } = props;
  const [ref, size] = useSize();
  const layout = useMemo(
    () => computeLayout(scene, ghost, fresh, size.w, size.h, props.inset),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [scene, ghost, fresh?.externalId, size.w, size.h, props.inset.top, props.inset.right, props.inset.bottom, props.inset.left],
  );
  const target = layout.boxes;
  // An identity that no longer exists was merged: its plate travels into the survivor.
  const frame = useTween(
    target,
    (key) => {
      if (!key.startsWith("entity:")) return null;
      const survivors = [...target.entries()].filter(([k]) => k.startsWith("entity:"));
      return survivors.length === 1 ? (survivors[0]?.[1] ?? null) : null;
    },
    1150,
  );

  const solo = scene.length === 1;
  // What each plate last said, so a merged-away identity keeps its words while it travels.
  const said = useRef(new Map<string, { title: string; sub: string }>());
  const plates = scene.map((s) => ({ s, box: frame.get(entityKey(s.entity.id)) })).filter((p): p is { s: SceneEntity; box: Box } => p.box !== undefined);
  const leaving = [...frame.entries()].filter(([key]) => key.startsWith("entity:") && !target.has(key));
  const pair = plates.length === 2 ? [...plates].sort((a, b) => a.box.x - b.box.x) : null;

  let arc: { d: string; apex: { x: number; y: number }; label: { x: number; y: number }; room: number } | null = null;
  if (pair && props.bond) {
    const [left, right] = [pair[0]!.box, pair[1]!.box];
    const from = { x: left.x + left.w / 2, y: left.y };
    const to = { x: right.x - right.w / 2, y: right.y };
    const mid = { x: (from.x + to.x) / 2, y: (from.y + to.y) / 2 };
    const lift = 58;
    arc = { d: `M${from.x},${from.y} Q${mid.x},${mid.y - lift} ${to.x},${to.y}`, apex: { x: mid.x, y: mid.y - lift / 2 }, label: { x: mid.x, y: mid.y - lift / 2 + 26 }, room: Math.max(90, to.x - from.x - 18) };
  }

  // A quoted passage that names the other identity: one thread from that document to that plate.
  let reach: string | null = null;
  if (props.mention) {
    const doc = layout.docs.find((d) => d.record?.id === props.mention?.recordId);
    const from = doc ? frame.get(doc.key) : undefined;
    const plate = frame.get(entityKey(props.mention.entityId));
    if (from && plate && target.has(entityKey(props.mention.entityId))) {
      const end = plateAnchor(plate, from.x, from.y);
      const start = { x: from.x, y: from.y + (from.y < plate.y ? DOC_H / 2 : -DOC_H / 2) };
      const bow = (start.y < plate.y ? 1 : -1) * -70;
      reach = `M${start.x},${start.y} C${start.x},${start.y + bow} ${end.x + (start.x - end.x) * 0.35},${end.y - bow * 0.9} ${end.x},${end.y}`;
    }
  }

  return (
    <div className={`cv${props.celebrate ? " cv-celebrate" : ""}${size.w - props.inset.left - props.inset.right < 800 ? " cv-compact" : ""}`} ref={ref}>
      <svg className="cv-threads" width={size.w} height={size.h} aria-hidden="true">
        {layout.docs.map((doc) => {
          const box = frame.get(doc.key);
          const plate = doc.owner ? frame.get(doc.owner) : undefined;
          if (!box || !plate || !doc.record) return null;
          const t = thread(plate, box);
          const id = doc.record.id;
          const lit = props.reading === id;
          const tone = props.cited.has(id) ? " cited" : props.read.has(id) ? " read" : "";
          return (
            <g key={doc.key} opacity={Math.min(box.o, plate.o)} className={`cv-thread${tone}${lit ? " lit" : ""}`}>
              <path d={t.d} />
              {lit && <path d={t.d} className="cv-pulse" pathLength={1} />}
              <circle cx={t.a.x} cy={t.a.y} r={2.4} />
              <circle cx={t.b.x} cy={t.b.y} r={2.4} />
            </g>
          );
        })}
        {arc && props.bond && (
          <g className={`cv-bond b-${props.bond.tone}`}>
            <path d={arc.d} />
            <circle className="cv-bond-halo" cx={arc.apex.x} cy={arc.apex.y} r={9} />
            <circle cx={arc.apex.x} cy={arc.apex.y} r={4.2} />
          </g>
        )}
        {reach && <path className="cv-reach" d={reach} pathLength={1} />}
      </svg>

      {arc && props.bond && (
        <span className={`cv-bond-label b-${props.bond.tone}`} style={{ left: arc.label.x, top: arc.label.y, maxWidth: arc.room }} key={props.bond.label}>
          {props.bond.label}
        </span>
      )}

      {leaving.map(([key, box]) => (
        <div key={key} className="cv-plate cv-plate-leaving" style={{ left: box.x, top: box.y, width: box.w, height: box.h, opacity: box.o }} aria-hidden="true">
          <span className="cv-plate-mark">
            <Premises />
          </span>
          <span className="cv-plate-text">
            <b>{said.current.get(key)?.title}</b>
            <i>{said.current.get(key)?.sub}</i>
          </span>
        </div>
      ))}

      {plates.map(({ s, box }) => {
        const face = faces.get(s.entity.id);
        const chosen = pick?.kind === "entity" && pick.id === s.entity.id;
        const verified = solo && props.verifiedRun !== null;
        const title = solo ? (face?.name ?? `Entity ${s.entity.id}`) : (face?.street ?? face?.name ?? `Entity ${s.entity.id}`);
        const sub = solo
          ? [face?.street, face?.place].filter(Boolean).join(", ") || "no address published"
          : [face?.street ? face.place : "no address published", face?.years].filter(Boolean).join(" · ");
        if (!solo) said.current.set(entityKey(s.entity.id), { title, sub });
        return (
          <button
            key={s.entity.id}
            className={`cv-plate${solo ? " solo" : ""}${chosen ? " chosen" : ""}${verified ? " verified" : ""}`}
            style={{ left: box.x, top: box.y, width: box.w, height: box.h, opacity: box.o }}
            onClick={() => onPick(chosen ? null : { kind: "entity", id: s.entity.id })}
            aria-pressed={chosen}
            aria-label={`${face?.name ?? "Identity"}, ${sub}, ${s.entity.records.length} documents`}
          >
            <span className="cv-plate-mark">{verified ? <Seal /> : <Premises />}</span>
            <span className="cv-plate-text">
              <b>{title}</b>
              <i>
                {verified && <em>Verified · </em>}
                {sub}
              </i>
            </span>
          </button>
        );
      })}

      {layout.docs.map((doc) => {
        const box = frame.get(doc.key);
        if (!box) return null;
        const style = { left: box.x, top: box.y, opacity: box.o };
        if (!doc.record) {
          if (!ghost) return null;
          const chosen = pick?.kind === "ghost";
          return (
            <button key={doc.key} className={`cv-doc ghost${chosen ? " chosen" : ""}`} style={style} onClick={() => onPick(chosen ? null : { kind: "ghost" })} aria-pressed={chosen}>
              <SourceGlyph type={ghost.source_type} />
              <span>{pretty(ghost.source_type)} filing</span>
              <em>Not added yet</em>
            </button>
          );
        }
        const record = doc.record;
        const isFresh = fresh !== null && record.external_id === fresh.externalId && record.source_system === fresh.system;
        const chosen = pick?.kind === "record" && pick.id === record.id;
        const cited = props.cited.has(record.id);
        const state = `${isFresh ? " fresh" : ""}${props.reading === record.id ? " reading" : ""}${props.read.has(record.id) ? " read" : ""}${cited ? " cited" : ""}${chosen ? " chosen" : ""}`;
        return (
          <button
            key={doc.key}
            className={`cv-doc${state}`}
            style={style}
            onClick={() => onPick(chosen ? null : { kind: "record", id: record.id })}
            aria-pressed={chosen}
            aria-label={`${pretty(record.source_type)}, ${record.document_date}${cited ? ", quoted" : ""}${isFresh ? ", new" : ""}`}
          >
            <SourceGlyph type={record.source_type} />
            <span>{pretty(record.source_type)}</span>
            {cited ? <em>Quoted</em> : isFresh ? <em>New</em> : null}
          </button>
        );
      })}
    </div>
  );
}

const Premises = () => (
  <svg width="30" height="30" viewBox="0 0 30 30" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M5 12.5 7 6h16l2 6.5M5 12.5c0 1.5 1.1 2.6 2.5 2.6s2.5-1.1 2.5-2.6c0 1.5 1.1 2.6 2.5 2.6s2.5-1.1 2.5-2.6c0 1.5 1.1 2.6 2.5 2.6s2.5-1.1 2.5-2.6c0 1.5 1.1 2.6 2.5 2.6S25 14 25 12.500" />
    <path d="M7 15.300V24h16v-8.700M12.500 24v-5h5v5" />
  </svg>
);

const Seal = () => (
  <svg width="30" height="30" viewBox="0 0 30 30" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <circle cx="15" cy="15" r="10.500" />
    <path className="cv-seal-tick" d="m10.300 15.400 3.200 3.200 6.300-6.800" pathLength={1} />
  </svg>
);
