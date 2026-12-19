// Add one new document and show exactly what the incremental update changed.
//
// The form posts to POST /records. The answer (IngestResult) is rendered as it
// came back: which entity the record joined, which entities merged, which
// facts were recomputed, and which questions are open again.
import { FormEvent, useState } from "react";
import { api, IngestResult, RecordIn } from "../api";
import { EntityNames } from "../names";
import { CaseQuestion } from "./InvestigationsPage";
import { Section, VerdictBadge } from "./ui";

const SOURCE_TYPES = ["registry", "court_record", "tax_transcript", "bank_statement", "application", "correspondence", "directory"];

const EMPTY: RecordIn = { source_type: "registry", source_system: "", external_id: "", document_date: "", raw_text: "" };

export function AddEvidencePage({ names }: { names: EntityNames }) {
  return (
    <>
      <h1>Add evidence</h1>
      <p className="lede">
        Paste one new document. It is ingested incrementally: only the entity it touches is recomputed, and any
        question it re-opens goes back to the investigation queue. Use synthetic text only.
      </p>
      <AddEvidenceForm names={names} />
    </>
  );
}

export function AddEvidenceForm(props: { names: EntityNames; initial?: RecordIn; onIngested?: (r: IngestResult) => void }) {
  const [record, setRecord] = useState<RecordIn>(props.initial ?? EMPTY);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<IngestResult | null>(null);
  const set = (field: keyof RecordIn) => (e: { target: { value: string } }) =>
    setRecord((r) => ({ ...r, [field]: e.target.value }));

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const answer = await api.addRecord(record);
      setResult(answer);
      props.onIngested?.(answer);
    } catch (failure) {
      setResult(null);
      setError(failure instanceof Error ? failure.message : String(failure));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <form className="evidence-form" onSubmit={submit}>
        <label>
          Source type
          <select value={record.source_type} onChange={set("source_type")}>
            {SOURCE_TYPES.map((t) => (
              <option key={t}>{t}</option>
            ))}
          </select>
        </label>
        <label>
          Source system
          <input required value={record.source_system} onChange={set("source_system")} placeholder="state_registry" />
        </label>
        <label>
          Document id in that system
          <input required value={record.external_id} onChange={set("external_id")} placeholder="filing-2025-0042" />
        </label>
        <label>
          Document date
          <input required type="date" value={record.document_date} onChange={set("document_date")} />
        </label>
        <label className="evidence-text">
          Document text
          <textarea required rows={7} value={record.raw_text} onChange={set("raw_text")} spellCheck={false} />
        </label>
        <div className="evidence-actions">
          <button type="submit" className="primary" disabled={busy}>
            {busy ? "Ingesting…" : "Ingest document"}
          </button>
          <span className="quiet">Sent to POST /records. The same document sent twice is stored once.</span>
        </div>
      </form>
      {error && <p className="error-note">Not ingested. {error}</p>}
      {result && <IngestResultView result={result} names={props.names} />}
    </>
  );
}

export function IngestResultView({ result, names }: { result: IngestResult; names: EntityNames }) {
  const changed = result.reconciliations;
  return (
    <Section title="What changed" aside={<span className="quiet">the API's answer to this ingest</span>}>
      <ul className="changes">
        <li>
          {result.created ? (
            <>
              Stored as <strong>record {result.record_id}</strong>.
            </>
          ) : (
            <>
              <strong>Already ingested</strong> as record {result.record_id}; nothing was stored twice.
            </>
          )}{" "}
          Compared with {result.candidates_compared} candidate record(s).
        </li>
        <li>
          {result.entity_created ? "It matched nothing, so it started a new entity: " : "It joined "}
          <a href={`#/entities/${result.entity_id}`}>entity {result.entity_id}</a>.
        </li>
        <li>
          {result.merged_entity_ids.length === 0
            ? "No entities were merged by the deterministic rules."
            : `The rules merged entities ${result.merged_entity_ids.join(", ")} into entity ${result.entity_id}.`}
        </li>
        <li>
          {changed.length} fact(s) of <a href={`#/entities/${result.entity_id}`}>entity {result.entity_id}</a> were
          recomputed.
        </li>
        <li>
          {result.open_cases.length === 0 ? (
            "No question is open for this entity."
          ) : (
            <>
              <strong>{result.open_cases.length} question(s) are open</strong> and can be{" "}
              <a href="#/investigations">investigated</a>:
              <ul>
                {result.open_cases.map((c) => (
                  <li key={`${c.kind}:${c.entity_a}:${c.entity_b}:${c.reconciliation_id}`}>
                    <CaseQuestion subject={c} names={names} />
                  </li>
                ))}
              </ul>
            </>
          )}
        </li>
      </ul>
      {changed.length > 0 && (
        <table className="grid compact">
          <thead>
            <tr>
              <th>Fact</th>
              <th>Verdict</th>
              <th>Value</th>
              <th>Why</th>
            </tr>
          </thead>
          <tbody>
            {changed.map((r) => (
              <tr key={r.id}>
                <td>
                  {r.attribute} {r.period && <span className="quiet">{r.period}</span>}
                </td>
                <td>
                  <VerdictBadge status={r.status} />
                </td>
                <td>
                  {r.status === "RESOLVED" && r.resolved_value !== null ? (
                    <span className="fact-value">{r.resolved_value}</span>
                  ) : (
                    <span className="fact-novalue">no value</span>
                  )}
                </td>
                <td className="quiet">
                  {r.rule}
                  {r.contradiction_type !== "NONE" ? ` · ${r.contradiction_type.replace(/_/g, " ").toLowerCase()}` : ""}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Section>
  );
}
