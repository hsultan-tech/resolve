// The contextual inspector of the workspace: whatever is selected in the graph
// (a document, an entity, a pair of entities, a verified link) is shown here
// with the stored data behind it.
//
// Document text is UNTRUSTED input. It is rendered only as React text nodes,
// never as HTML.
import { useState } from "react";
import { api, Evidence, GraphEdge, Investigation, MatchEdge, ProposalEvidence, Reconciliation, RecordIn } from "../api";
import { useLoad } from "../hooks";
import { SceneEntity, Selection, SourceGlyph } from "./SceneGraph";
import { asNumber, asString, Badge, ErrorNote, Json, Loading, pretty, VerdictBadge } from "./ui";

/** A claim of one record, with the fact it belongs to. */
interface RecordClaim {
  fact: Reconciliation;
  claim: Evidence;
  role: "supporting" | "conflicting";
}

export function claimsOfRecord(scene: SceneEntity[], recordId: number): RecordClaim[] {
  const out: RecordClaim[] = [];
  for (const s of scene) {
    for (const fact of s.facts) {
      for (const claim of fact.supporting) if (claim.record_id === recordId) out.push({ fact, claim, role: "supporting" });
      for (const claim of fact.conflicting) if (claim.record_id === recordId) out.push({ fact, claim, role: "conflicting" });
    }
  }
  return out.sort((a, b) => a.claim.span_start - b.claim.span_start);
}

interface Props {
  scene: SceneEntity[];
  selection: Selection;
  pending: RecordIn | null;
  run: Investigation | null; // the selected run: its cited quotes are marked in documents
  focusFact: number | null; // reconciliation id of a claim case
  onSelect: (selection: Selection) => void;
}

export function Inspector(props: Props) {
  const { scene, selection, onSelect } = props;
  if (selection?.kind === "record") {
    return (
      <DocumentView
        key={selection.id}
        recordId={selection.id}
        start={selection.start}
        end={selection.end}
        claims={claimsOfRecord(scene, selection.id)}
        cited={(props.run?.proposal?.evidence ?? []).filter((e) => e.record_id === selection.id)}
        run={props.run}
        onSelect={onSelect}
      />
    );
  }
  if (selection?.kind === "pending" && props.pending) return <PendingDocument record={props.pending} />;
  if (selection?.kind === "entity") {
    const found = scene.find((s) => s.entity.id === selection.id);
    if (found) return <EntityView item={found} focusFact={props.focusFact} onSelect={onSelect} />;
  }
  if (selection?.kind === "pair") return <PairView scene={scene} a={selection.a} b={selection.b} onSelect={onSelect} />;
  if (selection?.kind === "link") return <LinkView edge={selection.edge} onSelect={onSelect} />;
  return (
    <>
      {scene.length === 0 && <p className="empty">No entity is loaded for this case.</p>}
      {scene.map((item) => (
        <EntityView key={item.entity.id} item={item} focusFact={props.focusFact} onSelect={onSelect} compact={scene.length > 1} />
      ))}
    </>
  );
}

// ---------------------------------------------------------------- document --
interface Mark {
  start: number;
  end: number;
  kind: "claim" | "focus" | "cited";
  id?: number;
}
const RANK = { claim: 1, focus: 2, cited: 3 };

/** Cut the text at every mark boundary; each piece takes its strongest mark. */
function segments(text: string, marks: Mark[]) {
  const valid = marks.filter((m) => m.start >= 0 && m.end > m.start && m.end <= text.length);
  const cuts = [...new Set([0, text.length, ...valid.flatMap((m) => [m.start, m.end])])].sort((a, b) => a - b);
  return cuts.slice(0, -1).map((from, i) => {
    const to = cuts[i + 1] ?? text.length;
    const covering = valid.filter((m) => m.start <= from && m.end >= to).sort((a, b) => RANK[b.kind] - RANK[a.kind]);
    return { text: text.slice(from, to), mark: covering[0] ?? null, claimIds: covering.filter((m) => m.kind === "claim").map((m) => m.id) };
  });
}

function DocumentView(props: {
  recordId: number;
  start?: number;
  end?: number;
  claims: RecordClaim[];
  cited: ProposalEvidence[];
  run: Investigation | null;
  onSelect: Props["onSelect"];
}) {
  const record = useLoad(() => api.record(props.recordId), [props.recordId]);
  const [hot, setHot] = useState<number | null>(null);
  if (record.error) return <ErrorNote message={record.error} />;
  if (!record.data) return <Loading />;
  const doc = record.data;

  const marks: Mark[] = props.claims.map(({ claim }) => ({ start: claim.span_start, end: claim.span_end, kind: "claim", id: claim.claim_id }));
  if (props.start !== undefined && props.end !== undefined) marks.push({ start: props.start, end: props.end, kind: "focus" });
  // A cited quote is located by the stored offset; it is marked only if the text there is exactly the quote.
  const citedHere = props.cited.map((e) => ({ e, exact: doc.raw_text.slice(e.span_start, e.span_start + e.quote.length) === e.quote }));
  for (const { e, exact } of citedHere) if (exact) marks.push({ start: e.span_start, end: e.span_start + e.quote.length, kind: "cited" });

  return (
    <div className="insp">
      <header className="insp-head">
        <SourceGlyph type={doc.source_type} />
        <div>
          <h2>{pretty(doc.source_type)}</h2>
          <p className="insp-sub">
            record {doc.id} · {doc.source_system} · {doc.external_id}
          </p>
        </div>
      </header>
      <dl className="insp-meta">
        <div>
          <dt>Document date</dt>
          <dd>{doc.document_date}</dd>
        </div>
        <div>
          <dt>Entity</dt>
          <dd>
            {doc.entity_id === null ? "none" : <button className="linkish" onClick={() => props.onSelect({ kind: "entity", id: doc.entity_id as number })}>entity {doc.entity_id}</button>}
          </dd>
        </div>
        <div>
          <dt>sha256</dt>
          <dd className="mono">{doc.content_hash.slice(0, 12)}…</dd>
        </div>
      </dl>

      {citedHere.map(({ e, exact }) => (
        <p key={e.id} className="insp-cite">
          <span className="mk mk-cited">cited</span>
          Quoted as <code>{e.id}</code> in the proposal of run #{props.run?.id}
          {exact ? ", marked below." : ". The stored offset no longer matches this text, so nothing is marked."}
        </p>
      ))}

      <pre className="document">
        {segments(doc.raw_text, marks).map((piece, i) =>
          piece.mark ? (
            <mark key={i} className={`${piece.mark.kind}${piece.claimIds.includes(hot ?? -1) ? " hot" : ""}`}>
              {piece.text}
            </mark>
          ) : (
            <span key={i}>{piece.text}</span>
          ),
        )}
      </pre>
      <p className="quiet">Untrusted document text, rendered as plain text. Marked spans are stored character offsets.</p>

      <h4>Extracted claims</h4>
      {props.claims.length === 0 && <p className="quiet">No claim of this document is part of a fact of the entities in view.</p>}
      <div className="claims-list">
        {props.claims.map(({ fact, claim, role }) => (
          <div
            key={`${fact.id}:${claim.claim_id}`}
            className={`claim-row${hot === claim.claim_id ? " hot" : ""}`}
            onMouseEnter={() => setHot(claim.claim_id)}
            onMouseLeave={() => setHot(null)}
          >
            <div className="claim-attr">
              {fact.attribute.replace(/_/g, " ")}
              {fact.period && <span className="dim"> {fact.period}</span>}
            </div>
            <div className="claim-value mono">{claim.value}</div>
            <div className="claim-tags">
              {role === "supporting" ? (
                <Badge tone={fact.status === "RESOLVED" ? "good" : "muted"} title="This claim is listed as supporting in the fact's verdict">
                  supports {fact.status === "RESOLVED" ? "the verdict" : "a candidate"}
                </Badge>
              ) : (
                <Badge tone="bad" title="This claim is listed as conflicting in the fact's verdict">
                  conflicts
                </Badge>
              )}
              {claim.verified ? (
                <span className="claim-check" title="Span, value and document hash were re-checked by the API on this read">
                  span · value · hash verified
                </span>
              ) : (
                <Badge tone="bad">
                  failed:{" "}
                  {Object.entries(claim.checks)
                    .filter(([, ok]) => !ok)
                    .map(([name]) => name)
                    .join(", ")}
                </Badge>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function PendingDocument({ record }: { record: RecordIn }) {
  return (
    <div className="insp">
      <header className="insp-head">
        <SourceGlyph type={record.source_type} />
        <div>
          <h2>{pretty(record.source_type)}</h2>
          <p className="insp-sub">
            {record.source_system} · {record.external_id}
          </p>
        </div>
      </header>
      <p className="notice notice-warn">
        <strong>Not in the database.</strong> This document is the input of the ingest step. Nothing has been extracted from it yet.
      </p>
      <dl className="insp-meta">
        <div>
          <dt>Document date</dt>
          <dd>{record.document_date}</dd>
        </div>
      </dl>
      <pre className="document">{record.raw_text}</pre>
      <p className="quiet">Untrusted document text, rendered as plain text.</p>
    </div>
  );
}

// ------------------------------------------------------------------ entity --
function EntityView(props: { item: SceneEntity; focusFact: number | null; onSelect: Props["onSelect"]; compact?: boolean }) {
  const { entity, facts } = props.item;
  return (
    <div className="insp">
      <header className="insp-head">
        <span className="insp-entity-mark" aria-hidden="true" />
        <div>
          <h2>{entity.canonical_name ?? "(no name extracted)"}</h2>
          <p className="insp-sub">
            <a href={`#/entities/${entity.id}`}>entity {entity.id}</a> · {entity.records.length} source document
            {entity.records.length === 1 ? "" : "s"}
          </p>
        </div>
      </header>
      {facts.length === 0 && <p className="quiet">No claims were extracted for this entity.</p>}
      <div className="facts">
        {facts.map((fact) => (
          <FactRow key={fact.id} fact={fact} open={fact.id === props.focusFact || (!props.compact && fact.status === "UNRESOLVED")} onSelect={props.onSelect} />
        ))}
      </div>
    </div>
  );
}

function FactRow({ fact, open, onSelect }: { fact: Reconciliation; open: boolean; onSelect: Props["onSelect"] }) {
  const resolved = fact.status === "RESOLVED" && fact.resolved_value !== null;
  return (
    <details className={`factrow s-${fact.status}`} open={open}>
      <summary>
        <span className="factrow-attr">
          {fact.attribute.replace(/_/g, " ")}
          {fact.period && <span className="dim"> {fact.period}</span>}
        </span>
        {/* An abstention is shown as an abstention. No candidate is promoted to a value. */}
        <span className={resolved ? "factrow-value mono" : "factrow-value none"}>{resolved ? fact.resolved_value : "no value"}</span>
        <VerdictBadge status={fact.status} />
      </summary>
      <div className="factrow-body">
        <p className="rationale">{fact.rationale}</p>
        <p className="quiet">
          rule <code>{fact.rule}</code>
          {fact.contradiction_type !== "NONE" && (
            <>
              {" "}
              · contradiction <code>{fact.contradiction_type}</code>
            </>
          )}
        </p>
        {fact.candidates.length > 1 && (
          <div className="cands">
            {fact.candidates.map((c) => (
              <div key={c.value}>
                <span className="mono">{c.value}</span>
                <span className="dim">
                  score {c.score.toFixed(3)} · {c.claim_ids.length} claim{c.claim_ids.length === 1 ? "" : "s"}
                </span>
              </div>
            ))}
          </div>
        )}
        <ClaimLinks title="Supporting" claims={fact.supporting} role="supporting" onSelect={onSelect} />
        <ClaimLinks title="Conflicting" claims={fact.conflicting} role="conflicting" onSelect={onSelect} />
      </div>
    </details>
  );
}

function ClaimLinks(props: { title: string; claims: Evidence[]; role: string; onSelect: Props["onSelect"] }) {
  if (props.claims.length === 0) return null;
  return (
    <>
      <h4>
        {props.title} · {props.claims.length}
      </h4>
      {props.claims.map((claim) => (
        <button
          key={claim.claim_id}
          className={`claimlink r-${props.role}`}
          onClick={() => props.onSelect({ kind: "record", id: claim.record_id, start: claim.span_start, end: claim.span_end })}
          title="Open the quoted span in its source document"
        >
          <SourceGlyph type={claim.source_type} />
          <span className="claimlink-main">
            <span className="quote">{claim.quote}</span>
            <span className="dim">
              {pretty(claim.source_type)} #{claim.record_id} · {claim.document_date} · reads as <span className="mono">{claim.value}</span>
              {!claim.verified && " · evidence check FAILED"}
            </span>
          </span>
        </button>
      ))}
    </>
  );
}

// -------------------------------------------------------------------- pairs --
function PairView({ scene, a, b, onSelect }: { scene: SceneEntity[]; a: number; b: number; onSelect: Props["onSelect"] }) {
  const owner = new Map<number, number>();
  for (const s of scene) for (const r of s.entity.records) owner.set(r.id, s.entity.id);
  const seen = new Set<string>();
  const edges: MatchEdge[] = [];
  for (const s of scene) {
    for (const edge of s.entity.match_edges) {
      const pair = [owner.get(edge.record_a), owner.get(edge.record_b)].sort().join(":");
      const key = `${Math.min(edge.record_a, edge.record_b)}:${Math.max(edge.record_a, edge.record_b)}`;
      if (pair !== `${a}:${b}` || seen.has(key)) continue;
      seen.add(key);
      edges.push(edge);
    }
  }
  return (
    <div className="insp">
      <header className="insp-head">
        <span className="insp-pair-mark" aria-hidden="true" />
        <div>
          <h2>
            Entity {a} and entity {b}
          </h2>
          <p className="insp-sub">{edges.length} scored record pair(s) between them</p>
        </div>
      </header>
      <p className="rationale">
        The matching rules scored these pairs and could not decide. A pair below the match threshold is kept as
        <code> possible</code>: never merged by the rules, eligible for investigation.
      </p>
      <table className="grid compact">
        <thead>
          <tr>
            <th>Records</th>
            <th className="num">Score</th>
            <th>Decision</th>
            <th>Field weights</th>
          </tr>
        </thead>
        <tbody>
          {edges.map((edge) => {
            const weights = (edge.features.weights ?? {}) as Record<string, number>;
            const notes = (edge.features.notes ?? {}) as Record<string, string>;
            return (
              <tr key={`${edge.record_a}:${edge.record_b}`}>
                <td>
                  <button className="linkish" onClick={() => onSelect({ kind: "record", id: edge.record_a })}>
                    #{edge.record_a}
                  </button>{" "}
                  ↔{" "}
                  <button className="linkish" onClick={() => onSelect({ kind: "record", id: edge.record_b })}>
                    #{edge.record_b}
                  </button>
                </td>
                <td className="num">{edge.score.toFixed(1)}</td>
                <td>
                  <Badge tone={edge.decision === "match" ? "good" : edge.decision === "conflict" ? "bad" : "warn"}>{edge.decision}</Badge>
                </td>
                <td>
                  {Object.entries(weights).map(([field, weight]) => (
                    <span key={field} className={`weight ${weight < 0 ? "neg" : "pos"}`} title={notes[field] ?? ""}>
                      {field} {weight > 0 ? "+" : ""}
                      {weight}
                    </span>
                  ))}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function LinkView({ edge, onSelect }: { edge: GraphEdge; onSelect: Props["onSelect"] }) {
  const run = asNumber(edge.data.investigation_id);
  const a = asNumber(edge.data.record_a);
  const b = asNumber(edge.data.record_b);
  return (
    <div className="insp">
      <header className="insp-head">
        <span className="insp-link-mark" aria-hidden="true" />
        <div>
          <h2>Verified link</h2>
          <p className="insp-sub">
            {asString(edge.data.relationship) ?? "relationship"} · basis {asString(edge.data.basis) ?? "—"}
          </p>
        </div>
      </header>
      <p className="rationale">
        This link was written by the pipeline after the deterministic verifier accepted a proposal
        {run !== null ? (
          <>
            {" "}
            of <a href={`#/investigations/${run}`}>investigation #{run}</a>
          </>
        ) : null}
        . The rules replay it on every later run, so the merge holds.
      </p>
      <p>
        {a !== null && (
          <button className="linkish" onClick={() => onSelect({ kind: "record", id: a })}>
            record {a}
          </button>
        )}{" "}
        ↔{" "}
        {b !== null && (
          <button className="linkish" onClick={() => onSelect({ kind: "record", id: b })}>
            record {b}
          </button>
        )}
      </p>
      <h4>Stored edge</h4>
      <Json value={edge.data} />
    </div>
  );
}
