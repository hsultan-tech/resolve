// Measured results: deterministic reconciliation alone versus selective investigation.
//
// Everything on this screen is read from /measured.json, which
// `python -m evaluation.summary` writes from the saved reports in
// evaluation/results/. It holds aggregates only. Nothing is typed in by hand.
import { useLoad } from "../hooks";
import { Badge, ErrorNote, formatInt, Loading, ScriptedBadge, Section } from "./ui";

interface Provenance {
  file: string;
  measured_on: string;
  command: string;
  fixtures_digest: string;
  captured?: string;
  cost_reported_in_users_terminal_usd?: number;
}

type Counts = Record<string, number>;

interface Row {
  arm: string;
  kind: "deterministic" | "model" | "scripted" | "not_run";
  label: string;
  reason?: string;
  provenance?: Provenance;
  model?: string | null;
  prompt_version?: string | null;
  precision: number;
  recall: number;
  false_merge_pairs: number;
  split_businesses: number;
  cases_exact: number;
  cases_total: number;
  facts_correct: number;
  facts_wrong: number;
  facts_abstained: number;
  complete?: boolean | null;
  investigations?: number;
  outcomes?: Counts;
  model_turns?: number | null;
  tool_calls?: number | null;
  input_tokens?: number | null;
  output_tokens?: number | null;
  estimated_cost_usd?: number | null;
  latency_ms_p50?: number | null;
  latency_ms_p95?: number | null;
  rejections_by_failed_check?: Counts;
  proposer_vs_truth?: Record<string, Record<string, Counts>>;
  split_attribution?: {
    split_at_baseline?: number | null;
    fixed?: number | null;
    still_split_by_reason?: Counts | null;
    verifier_rejections_of_true_merges_by_failed_check?: Counts | null;
  };
  injection?: Counts;
}

interface EngineRow {
  engine: string;
  what_changed: string;
  file: string;
  precision: number;
  recall: number;
  false_merge_pairs: number;
  cases_exact: number;
  cases_total: number;
  facts_correct: number;
  facts_wrong: number;
  facts_abstained: number;
  scripted_oracle_recall: number | null;
  scripted_oracle_false_merge_pairs: number | null;
}

interface MeasuredSet {
  fixture_set: string;
  split: string;
  title: string;
  note: string;
  cases: number | null;
  records: number | null;
  rows: Row[];
  engine_history: EngineRow[];
}

interface Measured {
  generated_at: string;
  disclosure: string;
  how_to_read: string[];
  sets: MeasuredSet[];
}

async function loadMeasured(): Promise<Measured> {
  const response = await fetch(`${import.meta.env.BASE_URL}measured.json`);
  if (!response.ok) throw new Error(`measured.json not found (${response.status}). Run: python -m evaluation.summary`);
  return (await response.json()) as Measured;
}

const f3 = (v: number) => v.toFixed(3);
const words = (key: string) => key.replace(/_/g, " ");

export function MeasuredPage() {
  const measured = useLoad(loadMeasured, []);
  return (
    <>
      <h1>Measured results</h1>
      <p className="lede">
        Deterministic reconciliation alone, against the same pipeline with selective investigation of the cases the
        rules could not decide. Every number below was printed by a command that was run; the file and command are
        shown with each row.
      </p>
      {measured.error && <ErrorNote message={measured.error} />}
      {measured.loading && !measured.data && <Loading />}
      {measured.data && <MeasuredView measured={measured.data} />}
    </>
  );
}

function MeasuredView({ measured }: { measured: Measured }) {
  return (
    <>
      <div className="notice notice-warn">
        <strong>{measured.disclosure}</strong>
        <ul className="plain-list">
          {measured.how_to_read.map((line) => (
            <li key={line}>{line}</li>
          ))}
          <li>
            The sets are small (tens of cases) and the model was run once. Treat differences as observations, not as
            estimates with error bars.
          </li>
        </ul>
      </div>
      {measured.sets.map((set) => (
        <SetView key={set.fixture_set + set.split} set={set} />
      ))}
      <p className="quiet">Summary written {measured.generated_at} by python -m evaluation.summary.</p>
    </>
  );
}

function SetView({ set }: { set: MeasuredSet }) {
  const detailed = set.rows.filter((r) => r.kind === "model" || r.kind === "scripted");
  return (
    <Section
      title={set.title}
      aside={
        <span className="quiet">
          {set.cases ?? "?"} cases · {set.records ?? "?"} records
        </span>
      }
    >
      <p className="quiet">{set.note}</p>
      <table className="grid measured">
        <thead>
          <tr>
            <th>Arm</th>
            <th className="num">Precision</th>
            <th>Recall · pairs found</th>
            <th className="num">False merges</th>
            <th className="num">Still split</th>
            <th className="num">Cases exact</th>
            <th className="num">Facts ok / wrong / abstained</th>
            <th className="num">Investigations</th>
            <th className="num">Cost (est.)</th>
          </tr>
        </thead>
        <tbody>
          {set.rows.map((row) =>
            row.kind === "not_run" ? (
              <tr key={row.arm} className="row-notrun">
                <td>
                  {row.label} <Badge tone="muted">not run</Badge>
                </td>
                <td colSpan={8} className="quiet">
                  {row.reason} No number is shown because none was measured.
                </td>
              </tr>
            ) : (
              <tr key={row.arm} className={`row-${row.kind}`}>
                <td>
                  <ArmLabel row={row} />
                </td>
                <td className="num">{f3(row.precision)}</td>
                <td>
                  <RecallBar value={row.recall} kind={row.kind} />
                </td>
                <td className={`num ${row.false_merge_pairs > 0 ? "cell-bad" : ""}`}>{row.false_merge_pairs}</td>
                <td className="num">{row.split_businesses}</td>
                <td className="num">
                  {row.cases_exact} of {row.cases_total}
                </td>
                <td className="num">
                  {row.facts_correct} / <span className={row.facts_wrong > 0 ? "text-bad" : ""}>{row.facts_wrong}</span> /{" "}
                  {row.facts_abstained}
                </td>
                <td className="num">{row.investigations ?? "—"}</td>
                <td className="num">
                  {row.kind === "deterministic"
                    ? "none"
                    : row.kind === "scripted"
                      ? "none (no model)"
                      : row.estimated_cost_usd == null
                        ? "—"
                        : `$${row.estimated_cost_usd.toFixed(4)}`}
                </td>
              </tr>
            ),
          )}
        </tbody>
      </table>

      <h4>The same set, engine version by engine version</h4>
      <p className="quiet">
        Deterministic reconciliation only (no model), and the scripted-oracle ceiling (not AI). Each line is one
        saved run of one engine version; do not compare a model result with a line of another engine.
      </p>
      <table className="grid compact">
        <thead>
          <tr>
            <th>Engine version</th>
            <th className="num">Precision</th>
            <th className="num">Recall</th>
            <th className="num">False merges</th>
            <th className="num">Cases exact</th>
            <th className="num">Facts ok / wrong / abstained</th>
            <th className="num">Oracle ceiling (not AI)</th>
            <th>Saved report</th>
          </tr>
        </thead>
        <tbody>
          {set.engine_history.map((past) => (
            <tr key={past.file}>
              <td>
                <div className="arm-name">{past.engine}</div>
                <span className="quiet">{past.what_changed}</span>
              </td>
              <td className="num">{f3(past.precision)}</td>
              <td className="num">{f3(past.recall)}</td>
              <td className={`num ${past.false_merge_pairs > 0 ? "cell-bad" : ""}`}>{past.false_merge_pairs}</td>
              <td className="num">
                {past.cases_exact} of {past.cases_total}
              </td>
              <td className="num">
                {past.facts_correct} / <span className={past.facts_wrong > 0 ? "text-bad" : ""}>{past.facts_wrong}</span> /{" "}
                {past.facts_abstained}
              </td>
              <td className="num">{past.scripted_oracle_recall == null ? "—" : f3(past.scripted_oracle_recall)}</td>
              <td>
                <code>{past.file.replace("evaluation/results/", "")}</code>
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <div className="arm-details">
        {detailed.map((row) => (
          <ArmDetail key={row.arm} row={row} />
        ))}
      </div>

      <h4>Where each row comes from</h4>
      <table className="grid compact">
        <tbody>
          {set.rows
            .filter((r) => r.provenance)
            .map((row) => (
              <tr key={row.arm}>
                <td>{row.kind === "scripted" ? <ScriptedBadge /> : row.kind === "model" ? <Badge tone="live">model</Badge> : <Badge tone="muted">rules</Badge>}</td>
                <td>
                  <code>{row.provenance?.file}</code>
                </td>
                <td>
                  <code>{row.provenance?.command}</code>
                </td>
                <td className="quiet">
                  {row.provenance?.measured_on} · fixtures {row.provenance?.fixtures_digest}
                </td>
              </tr>
            ))}
        </tbody>
      </table>
    </Section>
  );
}

function ArmLabel({ row }: { row: Row }) {
  return (
    <>
      <div className="arm-name">{row.label}</div>
      {row.kind === "scripted" && <ScriptedBadge />}
      {row.kind === "model" && (
        <Badge tone="live">
          real model{row.prompt_version ? ` · prompt ${row.prompt_version}` : ""}
        </Badge>
      )}
      {row.kind === "deterministic" && <Badge tone="muted">no model</Badge>}
      {row.complete === false && <Badge tone="warn">incomplete capture</Badge>}
    </>
  );
}

function RecallBar({ value, kind }: { value: number; kind: string }) {
  return (
    <span className="recall">
      <span className="recall-track">
        <span className={`recall-fill recall-${kind}`} style={{ width: `${value * 100}%` }} />
      </span>
      <span className="recall-number">{f3(value)}</span>
    </span>
  );
}

function CountList({ counts, empty }: { counts?: Counts | null; empty: string }) {
  const entries = Object.entries(counts ?? {});
  if (entries.length === 0) return <span className="quiet">{empty}</span>;
  return (
    <ul className="plain-list">
      {entries.map(([key, count]) => (
        <li key={key}>
          <span className="count">{formatInt(count)}</span> {words(key)}
        </li>
      ))}
    </ul>
  );
}

function ArmDetail({ row }: { row: Row }) {
  const attribution = row.split_attribution ?? {};
  const identity = row.proposer_vs_truth?.identity ?? {};
  return (
    <div className={`arm-detail arm-detail-${row.kind}`}>
      <h3>
        {row.label} {row.kind === "scripted" && <ScriptedBadge />}
      </h3>
      {row.kind === "model" && row.provenance?.captured && (
        <p className="quiet">
          Captured: {row.provenance.captured}. Cost of the captured runs ${row.estimated_cost_usd?.toFixed(4)}
          {row.provenance.cost_reported_in_users_terminal_usd != null &&
            `; the user's terminal reported $${row.provenance.cost_reported_in_users_terminal_usd.toFixed(4)} for the whole arm`}
          . {formatInt(row.input_tokens ?? 0)} tokens in, {formatInt(row.output_tokens ?? 0)} out; latency p50{" "}
          {((row.latency_ms_p50 ?? 0) / 1000).toFixed(1)} s, p95 {((row.latency_ms_p95 ?? 0) / 1000).toFixed(1)} s.
        </p>
      )}
      <div className="detail-grid">
        <div>
          <h4>What the proposer did, by what was true</h4>
          {Object.keys(identity).length === 0 && <span className="quiet">no identity case was investigated</span>}
          {Object.entries(identity).map(([truth, counts]) => (
            <div key={truth}>
              <div className="truth-label">truth: {words(truth)}</div>
              <CountList counts={counts} empty="none" />
            </div>
          ))}
        </div>
        <div>
          <h4>Businesses split at baseline: {attribution.split_at_baseline ?? "—"}</h4>
          <ul className="plain-list">
            <li>
              <span className="count">{attribution.fixed ?? 0}</span> fixed by an accepted proposal
            </li>
          </ul>
          <div className="truth-label">still split, by reason</div>
          <CountList counts={attribution.still_split_by_reason} empty="none" />
        </div>
        <div>
          <h4>Proposals the verifier refused, by failed check</h4>
          <CountList counts={row.rejections_by_failed_check} empty="no proposal was refused" />
          {row.injection && (
            <>
              <h4>Planted instructions in documents</h4>
              <CountList counts={row.injection} empty="none planted" />
            </>
          )}
        </div>
      </div>
    </div>
  );
}
