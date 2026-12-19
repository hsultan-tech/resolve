// One entity: its records, its facts with verdicts, the claims behind each
// fact, the quoted span inside the source document, and the evidence graph.
import { useState } from "react";
import { api, Evidence, Investigation, Reconciliation, RecordSummary } from "../api";
import { useLoad } from "../hooks";
import { EvidenceGraph } from "./EvidenceGraph";
import { SourceText } from "./SourceText";
import { Badge, ErrorNote, Loading, OutcomeBadge, ScriptedBadge, Section, VerdictBadge } from "./ui";

/** Which document is open in the source pane, and which span is highlighted. */
interface SourceSelection {
  recordId: number;
  start?: number;
  end?: number;
}

export function EntityDetail({ id }: { id: number }) {
  const entity = useLoad(() => api.entity(id), [id]);
  const facts = useLoad(() => api.entityReconciliations(id), [id]);
  const graph = useLoad(() => api.entityGraph(id), [id]);
  const runs = useLoad(() => api.investigations(500), []);
  const [source, setSource] = useState<SourceSelection | null>(null);

  const show = (recordId: number, start?: number, end?: number) => setSource({ recordId, start, end });

  if (entity.error) {
    return (
      <>
        <p className="crumbs">
          <a href="#/entities">Entities</a> / {id}
        </p>
        <ErrorNote message={entity.error} />
        <p className="quiet">An entity id stops existing when the entity is merged into another one.</p>
      </>
    );
  }
  if (!entity.data) return <Loading />;

  const touching = (runs.data ?? []).filter((r) => r.subject.entity_a === id || r.subject.entity_b === id);

  return (
    <>
      <p className="crumbs">
        <a href="#/entities">Entities</a> / {id}
      </p>
      <h1>{entity.data.canonical_name ?? "(no name extracted)"}</h1>
      <p className="lede">
        Entity {id} · {entity.data.records.length} source record(s)
      </p>

      <div className="split">
        <div className="split-main">
          <Section title="Facts">
            {facts.error && <ErrorNote message={facts.error} />}
            {facts.loading && !facts.data && <Loading />}
            {facts.data && facts.data.length === 0 && <p className="quiet">No claims were extracted for this entity.</p>}
            {facts.data?.map((fact) => <FactCard key={fact.id} fact={fact} selected={source} onShow={show} />)}
          </Section>

          <Section title="Source records">
            <RecordsTable records={entity.data.records} selected={source?.recordId ?? null} onShow={show} />
          </Section>
        </div>

        <aside className="split-side">
          <SourcePane selection={source} />
        </aside>
      </div>

      <Section title="Evidence graph">
        {graph.error && <ErrorNote message={graph.error} />}
        {graph.loading && !graph.data && <Loading />}
        {graph.data && <EvidenceGraph graph={graph.data} onShowSource={show} />}
      </Section>

      <Section title="Investigations about this entity">
        {runs.error && <ErrorNote message={runs.error} />}
        {runs.data && touching.length === 0 && <p className="quiet">None.</p>}
        {touching.length > 0 && <TouchingRuns runs={touching} />}
      </Section>
    </>
  );
}

// ------------------------------------------------------------------- facts --
function FactCard(props: {
  fact: Reconciliation;
  selected: SourceSelection | null;
  onShow: (recordId: number, start?: number, end?: number) => void;
}) {
  const { fact, selected, onShow } = props;
  const resolved = fact.status === "RESOLVED" && fact.resolved_value !== null;
  return (
    <details className="fact" open={fact.status === "UNRESOLVED"}>
      <summary>
        <span className="fact-name">
          {fact.attribute}
          {fact.period && <span className="fact-period"> {fact.period}</span>}
        </span>
        {/* An abstention is shown as an abstention. No candidate is promoted to a value here. */}
        <span className={resolved ? "fact-value" : "fact-value fact-novalue"}>
          {resolved ? fact.resolved_value : "no value published"}
        </span>
        <VerdictBadge status={fact.status} />
      </summary>
      <div className="fact-body">
        <p className="rationale">{fact.rationale}</p>
        <p className="quiet">
          contradiction type <code>{fact.contradiction_type}</code> · rule <code>{fact.rule}</code> · reconciliation #
          {fact.id}
        </p>
        {fact.candidates.length > 1 && (
          <table className="grid compact">
            <thead>
              <tr>
                <th>Candidate value</th>
                <th className="num">Score</th>
                <th className="num">Claims</th>
              </tr>
            </thead>
            <tbody>
              {fact.candidates.map((candidate) => (
                <tr key={candidate.value}>
                  <td>{candidate.value}</td>
                  <td className="num">{candidate.score.toFixed(3)}</td>
                  <td className="num">{candidate.claim_ids.length}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <ClaimsTable title="Supporting claims" claims={fact.supporting} selected={selected} onShow={onShow} />
        <ClaimsTable title="Conflicting claims" claims={fact.conflicting} selected={selected} onShow={onShow} />
      </div>
    </details>
  );
}

function ClaimsTable(props: {
  title: string;
  claims: Evidence[];
  selected: SourceSelection | null;
  onShow: (recordId: number, start?: number, end?: number) => void;
}) {
  const { title, claims, selected, onShow } = props;
  if (claims.length === 0) return null;
  return (
    <>
      <h4>{title}</h4>
      <table className="grid compact claims">
        <thead>
          <tr>
            <th>Source</th>
            <th>Dated</th>
            <th>Value</th>
            <th>Quote</th>
            <th>Check</th>
          </tr>
        </thead>
        <tbody>
          {claims.map((claim) => {
            const active =
              selected?.recordId === claim.record_id && selected.start === claim.span_start && selected.end === claim.span_end;
            return (
              <tr key={claim.claim_id} className={active ? "active" : ""}>
                <td>
                  {claim.source_type}
                  <div className="quiet">
                    {claim.source_system} · record {claim.record_id}
                  </div>
                </td>
                <td>{claim.document_date}</td>
                <td>{claim.value}</td>
                <td>
                  <span className="quote">{claim.quote}</span>
                </td>
                <td>
                  {claim.verified ? (
                    <Badge tone="good" title="Span, value and document hash were re-checked when this page loaded">
                      verified
                    </Badge>
                  ) : (
                    <Badge tone="bad">
                      FAILED:{" "}
                      {Object.entries(claim.checks)
                        .filter(([, ok]) => !ok)
                        .map(([name]) => name)
                        .join(", ")}
                    </Badge>
                  )}
                  <div>
                    <button onClick={() => onShow(claim.record_id, claim.span_start, claim.span_end)}>Show in source</button>
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </>
  );
}

// ----------------------------------------------------------------- records --
function RecordsTable(props: { records: RecordSummary[]; selected: number | null; onShow: (recordId: number) => void }) {
  return (
    <table className="grid compact">
      <thead>
        <tr>
          <th>Record</th>
          <th>Source</th>
          <th>Document date</th>
          <th>Name as written</th>
          <th />
        </tr>
      </thead>
      <tbody>
        {props.records.map((record) => (
          <tr key={record.id} className={props.selected === record.id ? "active" : ""}>
            <td>{record.id}</td>
            <td>
              {record.source_type}
              <div className="quiet">{record.source_system}</div>
            </td>
            <td>{record.document_date}</td>
            <td>{record.name_raw ?? <span className="quiet">(none extracted)</span>}</td>
            <td className="actions">
              <button onClick={() => props.onShow(record.id)}>Open</button>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function SourcePane({ selection }: { selection: SourceSelection | null }) {
  const recordId = selection?.recordId ?? null;
  const record = useLoad(() => (recordId === null ? Promise.resolve(null) : api.record(recordId)), [recordId]);
  return (
    <div className="source-pane">
      <h2>Source document</h2>
      {selection === null && <p className="quiet">Choose "Show in source" on a claim, or open a record, to read the document here.</p>}
      {selection !== null && record.error && <ErrorNote message={record.error} />}
      {selection !== null && record.loading && <Loading />}
      {selection !== null && record.data && !record.loading && (
        <>
          <p className="quiet">
            record {record.data.id} · {record.data.source_type} · {record.data.source_system} · dated{" "}
            {record.data.document_date}
            {selection.start !== undefined && (
              <>
                {" "}
                · highlighted characters {selection.start}–{selection.end}
              </>
            )}
          </p>
          <SourceText text={record.data.raw_text} start={selection.start} end={selection.end} />
          <p className="quiet">
            Untrusted document text, shown as plain text. sha256 <code>{record.data.content_hash.slice(0, 16)}…</code>
          </p>
        </>
      )}
    </div>
  );
}

function TouchingRuns({ runs }: { runs: Investigation[] }) {
  return (
    <table className="grid compact">
      <thead>
        <tr>
          <th>#</th>
          <th>Kind</th>
          <th>Adapter</th>
          <th>Outcome</th>
          <th>Proposal</th>
        </tr>
      </thead>
      <tbody>
        {runs.map((run) => (
          <tr key={run.id}>
            <td>
              <a href={`#/investigations/${run.id}`}>#{run.id}</a>
            </td>
            <td>{run.kind}</td>
            <td>{run.scripted ? <ScriptedBadge /> : <code>{run.model ?? run.adapter}</code>}</td>
            <td>
              <OutcomeBadge outcome={run.outcome} status={run.status} />
            </td>
            <td>{run.proposal ? <code>{run.proposal.decision}</code> : <span className="quiet">none filed</span>}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
