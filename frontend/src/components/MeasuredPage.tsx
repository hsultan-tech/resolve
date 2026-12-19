// Evaluation: deterministic reconciliation alone versus selective investigation,
// and one scale run on generated data.
//
// Everything on this screen is read at runtime from two static files:
//   /measured.json  written by `python -m evaluation.summary` from the saved
//                   reports in evaluation/results/ (aggregates only);
//   /scale.json     optional: one report of `python -m evaluation.run`, with
//                   the command, the time and the engine it was run on.
// No number is typed in by hand. Differences and rates shown here are
// computed from two numbers of the same file and say so.
//
// A number names its engine: the live model row is only ever compared with the
// baseline of the engine it ran on, never with the current engine's baseline.
import { ReactNode } from "react";
import { useLoad } from "../hooks";
import { Badge, ErrorNote, formatInt, Loading, ScriptedBadge } from "./ui";
import { LiveDemo, LiveDemonstrations } from "./LiveDemonstration";
import "./measured.css";

// ------------------------------------------------------------ measured.json --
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

/** One engine version measured on the same set. Every field may be missing. */
interface EngineHistoryRow {
  engine?: string;
  what_changed?: string;
  file?: string;
  precision?: number | null;
  recall?: number | null;
  false_merge_pairs?: number | null;
  cases_exact?: number | null;
  cases_total?: number | null;
  facts_correct?: number | null;
  facts_wrong?: number | null;
  facts_abstained?: number | null;
  scripted_oracle_recall?: number | null;
  scripted_oracle_false_merge_pairs?: number | null;
}

interface MeasuredSet {
  fixture_set: string;
  split: string;
  title: string;
  note: string;
  cases: number | null;
  records: number | null;
  rows: Row[];
  engine_history?: EngineHistoryRow[] | null;
}

interface Measured {
  generated_at: string;
  disclosure: string;
  how_to_read: string[];
  sets: MeasuredSet[];
  live_demonstrations?: LiveDemo[] | null; // a recorded real-model run of the demo: not a benchmark
}

// --------------------------------------------------------------- scale.json --
// The report is whatever `evaluation.run` printed. Every field is optional
// here, so a report from an older or newer engine still renders what it has.
interface ScaleReport {
  dataset?: { seed?: number; profile?: string; businesses?: number; records?: number; disclosure?: string };
  pipeline?: {
    ingest?: { received?: number; inserted?: number; claims?: number; seconds?: number };
    resolution?: {
      records?: number;
      entities?: number;
      exhaustive_pairs?: number;
      candidate_pairs?: number;
      blocks?: number;
      largest_block?: number;
      skipped_oversized_blocks?: number;
      match_edges?: number;
      possible_edges?: number;
      timings?: Record<string, number>;
      seconds?: number;
    };
    reconciliation?: { reconciliations?: number; by_status?: Counts; seconds?: number };
    total_seconds?: number;
  };
  blocking?: {
    exhaustive_pairs?: number;
    candidate_pairs?: number;
    reduction_ratio?: number | null;
    true_pairs?: number;
    true_pairs_kept?: number;
    pair_completeness?: number | null;
  };
  entity_resolution?: {
    records?: number;
    true_businesses?: number;
    predicted_entities?: number;
    pairwise_precision?: number | null;
    pairwise_recall?: number | null;
    false_merge_pairs?: number;
    missed_pairs?: number;
    split_businesses?: number;
  };
  reconciliation?: {
    overall?: {
      correct?: number;
      wrong?: number;
      unresolved?: number;
      insufficient?: number;
      missing?: number;
      total?: number;
      resolution_precision?: number | null;
      coverage?: number | null;
    };
  };
  incremental?: {
    records?: number;
    outcomes?: Counts;
    latency_ms?: { p50?: number; p95?: number; max?: number };
  } | null;
  evidence?: { claims?: number; claims_with_broken_span?: number; resolved_without_supporting_claim?: number };
}

interface Scale {
  command?: string;
  measured_at?: string;
  engine?: string;
  report?: ScaleReport;
}

async function loadMeasured(): Promise<Measured> {
  const response = await fetch(`${import.meta.env.BASE_URL}measured.json`);
  if (!response.ok) throw new Error(`measured.json not found (${response.status}). Run: python -m evaluation.summary`);
  return (await response.json()) as Measured;
}

/** null when no scale run is saved (missing file, or the dev server's HTML fallback). */
async function loadScale(): Promise<Scale | null> {
  try {
    const response = await fetch(`${import.meta.env.BASE_URL}scale.json`);
    if (!response.ok) return null;
    const parsed: unknown = JSON.parse(await response.text());
    if (!parsed || typeof parsed !== "object" || !("report" in parsed)) return null;
    return parsed as Scale;
  } catch {
    return null;
  }
}

// ------------------------------------------------------------------ helpers --
const DASH = "—";
const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const f3 = (v: unknown) => (isNum(v) ? v.toFixed(3) : DASH);
const int = (v: unknown) => (isNum(v) ? formatInt(v) : DASH);
const usd = (v: unknown) => (isNum(v) ? `$${v.toFixed(4)}` : DASH);
const secs = (v: unknown) => (isNum(v) ? `${v < 10 ? v.toFixed(2) : v.toFixed(1)} s` : DASH);
const seconds = (ms: unknown) => (isNum(ms) ? `${(ms / 1000).toFixed(1)} s` : DASH);
const words = (key: string) => key.replace(/[_:]/g, " ");
/** The engine a row was measured on: the text after the last " - " of its label, as the file wrote it. */
function engineOf(row: Row | undefined): string | null {
  if (!row) return null;
  const at = row.label.lastIndexOf(" - ");
  return at < 0 ? null : row.label.slice(at + 3).trim() || null;
}
const signed = (v: number, digits = 3) => `${v > 0 ? "+" : v < 0 ? "−" : "±"}${Math.abs(v).toFixed(digits)}`;

// --------------------------------------------------------------------- page --
export function MeasuredPage() {
  const measured = useLoad(loadMeasured, []);
  const scale = useLoad(loadScale, []);
  return (
    <div className="ev">
      <h1>Evaluation</h1>
      <p className="lede">
        Rules alone against the same pipeline with selective investigation, on hand-written fixtures. Each number
        was printed by a command that was run; its file and command are listed with it.
      </p>
      {measured.error && <ErrorNote message={measured.error} />}
      {measured.loading && !measured.data && <Loading />}
      {measured.data && <Disclosure measured={measured.data} />}
      {measured.data?.sets.map((set) => <SetView key={set.fixture_set + set.split} set={set} />)}
      <ScaleSection scale={scale.data} loading={scale.loading} />
      <LiveDemonstrations demos={measured.data?.live_demonstrations} />
      {measured.data && (
        <p className="quiet ev-foot">
          Fixture summary written {measured.data.generated_at} by <code>python -m evaluation.summary</code>.
        </p>
      )}
    </div>
  );
}

function Disclosure({ measured }: { measured: Measured }) {
  return (
    <div className="notice notice-warn ev-disclosure">
      <strong>{measured.disclosure}</strong>
      <ul>
        {measured.how_to_read.map((line) => (
          <li key={line}>{line}</li>
        ))}
        <li>
          The sets are small (tens of cases) and the model was run once. Treat differences as observations, not
          estimates with error bars.
        </li>
      </ul>
    </div>
  );
}

// --------------------------------------------------------------- one set --
function SetView({ set }: { set: MeasuredSet }) {
  // Rows are grouped by what they are, never by their position in the file.
  const live = set.rows.find((r) => r.kind === "model");
  const liveBaseline = set.rows.find((r) => r.arm === "baseline-at-live-run");
  const notRun = set.rows.filter((r) => r.kind === "not_run");
  const current = [
    ...set.rows.filter((r) => r.kind === "deterministic" && r !== liveBaseline),
    ...set.rows.filter((r) => r.kind === "scripted"),
  ];
  const detailed = set.rows.filter((r) => r.kind === "model" || r.kind === "scripted");
  const liveEngine = engineOf(live) ?? engineOf(liveBaseline);
  const currentEngine = engineOf(current[0]) ?? engineOf(notRun.find((r) => engineOf(r)));
  const historical = liveEngine !== null && currentEngine !== null && liveEngine !== currentEngine;

  return (
    <section className="ev-set">
      <header className="ev-set-head">
        <h2>{set.title}</h2>
        <span className="ev-set-meta">
          <code>{set.fixture_set}</code> / <code>{set.split}</code>
          <span>{set.cases ?? "?"} cases</span>
          <span>{set.records ?? "?"} records</span>
        </span>
      </header>
      <p className="ev-note">{set.note}</p>

      {live && (
        <Group
          title="Deterministic vs live hybrid"
          engine={liveEngine}
          tag={historical ? <Badge tone="warn">historical engine</Badge> : undefined}
          caption={
            (historical
              ? "Historical: measured on the engine named in the row labels, not the current engine. "
              : "") +
            (liveBaseline
              ? "Both rows share one engine, so the difference between them is what the model added through the verifier."
              : "")
          }
        >
          {liveBaseline ? (
            <LiveComparison baseline={liveBaseline} live={live} />
          ) : (
            <>
              <p className="quiet">
                This file holds no baseline measured on the same engine as the model run, so no before-and-after is
                drawn.
              </p>
              <ArmBars rows={[live]} />
            </>
          )}
        </Group>
      )}

      {(current.length > 0 || notRun.length > 0) && (
        <Group
          title="Current engine"
          engine={currentEngine}
          caption="Rules alone, and the scripted proposers that bracket what the verifier lets through. Scripted rows are not AI and say nothing about model quality."
        >
          {current.length > 0 && <ArmBars rows={current} />}
          {notRun.map((row) => (
            <p key={row.arm} className="ev-notrun">
              <span className="ev-notrun-name">{row.label}</span>
              <Badge tone="muted">not run</Badge>
              <span>{row.reason ?? "No run of this arm is saved."} No number is shown because none was measured.</span>
            </p>
          ))}
        </Group>
      )}

      <EngineHistory rows={set.engine_history} />

      <h3 className="ev-sub">Every row</h3>
      <RowsTable rows={set.rows} />

      {detailed.length > 0 && (
        <>
          <h3 className="ev-sub">What each proposer did</h3>
          <div className="ev-details">
            {detailed.map((row) => (
              <ArmDetail key={row.arm} row={row} />
            ))}
          </div>
        </>
      )}

      <h3 className="ev-sub">Where each row comes from</h3>
      <ProvenanceTable rows={set.rows} />
    </section>
  );
}

/** The same set measured on each engine version, in the order the file lists them. */
function EngineHistory({ rows }: { rows?: EngineHistoryRow[] | null }) {
  if (!Array.isArray(rows) || rows.length === 0) return null;
  const bad = (v: unknown) => (isNum(v) && v > 0 ? "ev-bad" : "");
  return (
    <>
      <h3 className="ev-sub">Engine history</h3>
      <div className="ev-group ev-history">
        <p className="ev-caption">
          Rules alone on each engine version, oldest first. The hatched bar is the scripted oracle on that engine{" "}
          <ScriptedBadge />: an upper bound through the verifier, not a model result.
        </p>
        <div className="ev-hist-row ev-hist-head">
          <span>Engine</span>
          <span />
          <AxisHead />
          <span className="ev-arm-col">Precision</span>
          <span className="ev-arm-col">False merges</span>
          <span className="ev-arm-col">Cases exact</span>
          <span className="ev-arm-col">Facts ok / wrong / abstained</span>
        </div>
        {rows.map((row, index) => (
          <div key={`${row.engine ?? ""}:${index}`} className="ev-hist-row">
            <span className="ev-hist-engine">
              <span>{row.engine ?? "unnamed engine"}</span>
              {row.what_changed && <span className="ev-hist-what">{row.what_changed}</span>}
              {row.file && <span className="ev-hist-file">{row.file}</span>}
            </span>
            <span className="ev-arm-metric">
              <span>Recall</span>
              <span>Oracle</span>
            </span>
            <span className="ev-arm-bars">
              <RatioBar value={row.recall} kind="deterministic" />
              <RatioBar value={row.scripted_oracle_recall} kind="scripted" />
            </span>
            <span className="ev-arm-col ev-num">{f3(row.precision)}</span>
            <span className="ev-arm-col ev-num">
              <span className={bad(row.false_merge_pairs)}>{int(row.false_merge_pairs)}</span>
              <small className={bad(row.scripted_oracle_false_merge_pairs)}>
                oracle {int(row.scripted_oracle_false_merge_pairs)}
              </small>
            </span>
            <span className="ev-arm-col ev-num">
              {int(row.cases_exact)}
              <small>of {int(row.cases_total)}</small>
            </span>
            <span className="ev-arm-col ev-num ev-hist-facts">
              <span>
                {int(row.facts_correct)} / <span className={bad(row.facts_wrong)}>{int(row.facts_wrong)}</span> /{" "}
                {int(row.facts_abstained)}
              </span>
            </span>
          </div>
        ))}
      </div>
    </>
  );
}

function Group(props: {
  title: string;
  engine?: string | null;
  tag?: ReactNode;
  caption?: string;
  children: ReactNode;
}) {
  return (
    <div className="ev-group">
      <div className="ev-group-head">
        <h3>{props.title}</h3>
        {props.engine && <span className="ev-engine">{props.engine}</span>}
        {props.tag}
      </div>
      {props.caption && <p className="ev-caption">{props.caption}</p>}
      {props.children}
    </div>
  );
}

function KindMark({ row }: { row: Row }) {
  if (row.kind === "scripted") return <ScriptedBadge />;
  if (row.kind === "model") {
    return <Badge tone="live">real model{row.prompt_version ? `, prompt ${row.prompt_version}` : ""}</Badge>;
  }
  return <Badge tone="muted">rules only</Badge>;
}

/** A value between 0 and 1 on a shared axis, labelled with its number. */
function RatioBar({ value, kind }: { value: unknown; kind: Row["kind"] }) {
  const width = isNum(value) ? Math.max(0, Math.min(1, value)) * 100 : 0;
  return (
    <span className="ev-ratio">
      <span className="ev-track">
        <span className="ev-tick" style={{ left: "25%" }} />
        <span className="ev-tick" style={{ left: "50%" }} />
        <span className="ev-tick" style={{ left: "75%" }} />
        <span className={`ev-fill ev-fill-${kind}`} style={{ width: `${width}%` }} />
      </span>
      <span className="ev-ratio-num">{f3(value)}</span>
    </span>
  );
}

/** Facts as one bar: correct, wrong, and abstained are all shown; an abstention is never hidden. */
function FactsBar({ row }: { row: Row }) {
  const total = row.facts_correct + row.facts_wrong + row.facts_abstained;
  const share = (n: number) => (total > 0 ? `${(n / total) * 100}%` : "0%");
  return (
    <span className="ev-facts">
      <span className="ev-facts-bar" role="img" aria-label={`${row.facts_correct} correct, ${row.facts_wrong} wrong, ${row.facts_abstained} abstained`}>
        <span className="ev-seg-correct" style={{ width: share(row.facts_correct) }} />
        <span className="ev-seg-wrong" style={{ width: share(row.facts_wrong) }} />
        <span className="ev-seg-abstained" style={{ width: share(row.facts_abstained) }} />
      </span>
      <span className="ev-facts-key">
        <span>
          <i className="ev-key ev-seg-correct" />
          {row.facts_correct} correct
        </span>
        <span className={row.facts_wrong > 0 ? "ev-bad" : ""}>
          <i className="ev-key ev-seg-wrong" />
          {row.facts_wrong} wrong
        </span>
        <span>
          <i className="ev-key ev-seg-abstained" />
          {row.facts_abstained} abstained
        </span>
      </span>
    </span>
  );
}

function AxisHead() {
  return (
    <span className="ev-axis" aria-hidden="true">
      <span>0</span>
      <span>0.25</span>
      <span>0.5</span>
      <span>0.75</span>
      <span>1</span>
    </span>
  );
}

/** One block per arm: recall and precision on a shared axis, then counts. */
function ArmBars({ rows }: { rows: Row[] }) {
  return (
    <div className="ev-arms">
      <div className="ev-arm ev-arm-head">
        <span />
        <span className="ev-arm-metric" />
        <AxisHead />
        <span className="ev-arm-col">False merges</span>
        <span className="ev-arm-col">Still split</span>
        <span className="ev-arm-col">Cases exact</span>
        <span className="ev-arm-facts-head">Facts</span>
      </div>
      {rows.map((row) => (
        <div key={row.arm} className="ev-arm">
          <span className="ev-arm-name">
            <span>{row.label}</span>
            <span>
              <KindMark row={row} />
              {row.complete === false && <Badge tone="warn">incomplete capture</Badge>}
            </span>
          </span>
          <span className="ev-arm-metric">
            <span>Recall</span>
            <span>Precision</span>
          </span>
          <span className="ev-arm-bars">
            <RatioBar value={row.recall} kind={row.kind} />
            <RatioBar value={row.precision} kind={row.kind} />
          </span>
          <span className={`ev-arm-col ev-num ${row.false_merge_pairs > 0 ? "ev-bad" : ""}`}>
            {row.false_merge_pairs}
            <small>pairs</small>
          </span>
          <span className="ev-arm-col ev-num">
            {row.split_businesses}
            <small>businesses</small>
          </span>
          <span className="ev-arm-col ev-num">
            {row.cases_exact}
            <small>of {row.cases_total}</small>
          </span>
          <FactsBar row={row} />
        </div>
      ))}
    </div>
  );
}

function LiveComparison({ baseline, live }: { baseline: Row; live: Row }) {
  const recallChange = live.recall - baseline.recall;
  const captured = live.provenance?.captured;
  const terminal = live.provenance?.cost_reported_in_users_terminal_usd;
  return (
    <>
      <ArmBars rows={[baseline, live]} />
      <div className="ev-live">
        <div className="ev-delta">
          <span className="ev-delta-label">Recall, same engine</span>
          <span className="ev-delta-value">
            {f3(baseline.recall)} <span className="ev-arrow">to</span> {f3(live.recall)}
          </span>
          <span className="ev-delta-sub">
            {signed(recallChange)} (difference of the two rows above); precision {f3(baseline.precision)} to{" "}
            {f3(live.precision)}; false merges {baseline.false_merge_pairs} to {live.false_merge_pairs}; still split{" "}
            {baseline.split_businesses} to {live.split_businesses}.
          </span>
        </div>
        <dl className="ev-stats">
          <Stat label="Investigations" value={int(live.investigations)} sub={outcomeText(live.outcomes)} />
          <Stat
            label="Model turns / tool calls"
            value={`${int(live.model_turns)} / ${int(live.tool_calls)}`}
            sub={live.model ?? undefined}
          />
          <Stat label="Tokens in / out" value={`${int(live.input_tokens)} / ${int(live.output_tokens)}`} />
          <Stat
            label="Inference cost (list-price estimate)"
            value={usd(live.estimated_cost_usd)}
            sub={
              isNum(terminal)
                ? `captured runs; the user's terminal reported ${usd(terminal)} for the whole arm`
                : "captured runs"
            }
          />
          <Stat label="Latency per investigation" value={`p50 ${seconds(live.latency_ms_p50)}`} sub={`p95 ${seconds(live.latency_ms_p95)}`} />
          <Stat
            label="Capture"
            value={live.complete === false ? "incomplete" : live.complete === true ? "complete" : DASH}
            sub={captured}
            tone={live.complete === false ? "warn" : undefined}
          />
        </dl>
      </div>
    </>
  );
}

function outcomeText(outcomes?: Counts): string | undefined {
  const entries = Object.entries(outcomes ?? {});
  if (entries.length === 0) return undefined;
  return entries.map(([key, count]) => `${count} ${words(key)}`).join(", ");
}

function Stat(props: { label: string; value: ReactNode; sub?: ReactNode; tone?: "warn" | "bad" }) {
  return (
    <div className={`ev-stat ${props.tone ? "ev-stat-" + props.tone : ""}`}>
      <dt>{props.label}</dt>
      <dd>{props.value}</dd>
      {props.sub && <dd className="ev-stat-sub">{props.sub}</dd>}
    </div>
  );
}

// ------------------------------------------------------------- full table --
function RowsTable({ rows }: { rows: Row[] }) {
  return (
    <div className="ev-scroll">
      <table className="grid compact ev-table">
        <thead>
          <tr>
            <th>Arm</th>
            <th className="num">Precision</th>
            <th className="num">Recall</th>
            <th className="num">False merges</th>
            <th className="num">Still split</th>
            <th className="num">Cases exact</th>
            <th className="num">Facts ok / wrong / abstained</th>
            <th className="num">Investigations</th>
            <th className="num">Cost (est.)</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) =>
            row.kind === "not_run" ? (
              <tr key={row.arm} className="ev-row-notrun">
                <td>
                  <div className="ev-table-arm">{row.label}</div>
                  <Badge tone="muted">not run</Badge>
                </td>
                <td colSpan={8} className="quiet">
                  {row.reason} No number is shown because none was measured.
                </td>
              </tr>
            ) : (
              <tr key={row.arm}>
                <td>
                  <div className="ev-table-arm">{row.label}</div>
                  <KindMark row={row} />
                  {row.complete === false && <Badge tone="warn">incomplete capture</Badge>}
                </td>
                <td className="num">{f3(row.precision)}</td>
                <td className="num">{f3(row.recall)}</td>
                <td className={`num ${row.false_merge_pairs > 0 ? "ev-bad" : ""}`}>{row.false_merge_pairs}</td>
                <td className="num">{row.split_businesses}</td>
                <td className="num">
                  {row.cases_exact} of {row.cases_total}
                </td>
                <td className="num">
                  {row.facts_correct} / <span className={row.facts_wrong > 0 ? "ev-bad" : ""}>{row.facts_wrong}</span> /{" "}
                  {row.facts_abstained}
                </td>
                <td className="num">{row.investigations ?? DASH}</td>
                <td className="num">
                  {row.kind === "deterministic"
                    ? "none"
                    : row.kind === "scripted"
                      ? "none (no model)"
                      : usd(row.estimated_cost_usd)}
                </td>
              </tr>
            ),
          )}
        </tbody>
      </table>
    </div>
  );
}

function CountList({ counts, empty }: { counts?: Counts | null; empty: string }) {
  const entries = Object.entries(counts ?? {});
  if (entries.length === 0) return <span className="quiet">{empty}</span>;
  return (
    <ul className="plain-list ev-counts">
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
  const refusedTrue = attribution.verifier_rejections_of_true_merges_by_failed_check;
  return (
    <div className="ev-detail">
      <div className="ev-detail-head">
        <span>{row.label}</span>
        <KindMark row={row} />
      </div>
      <div className="ev-detail-grid">
        <div>
          <h4>Proposer, by what was true</h4>
          {Object.keys(identity).length === 0 && <span className="quiet">no identity case was investigated</span>}
          {Object.entries(identity).map(([truth, counts]) => (
            <div key={truth} className="ev-truth">
              <div className="ev-truth-label">truth: {words(truth)}</div>
              <CountList counts={counts} empty="none" />
            </div>
          ))}
        </div>
        <div>
          <h4>Businesses split at baseline: {attribution.split_at_baseline ?? DASH}</h4>
          <ul className="plain-list ev-counts">
            <li>
              <span className="count">{attribution.fixed ?? 0}</span> fixed by an accepted proposal
            </li>
          </ul>
          <div className="ev-truth-label">still split, by reason</div>
          <CountList counts={attribution.still_split_by_reason} empty="none" />
        </div>
        <div>
          <h4>Proposals the verifier refused, by failed check</h4>
          <CountList counts={row.rejections_by_failed_check} empty="no proposal was refused" />
          {refusedTrue && Object.keys(refusedTrue).length > 0 && (
            <>
              <div className="ev-truth-label">of which were true merges</div>
              <CountList counts={refusedTrue} empty="none" />
            </>
          )}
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

function ProvenanceTable({ rows }: { rows: Row[] }) {
  const sourced = rows.filter((r) => r.provenance);
  if (sourced.length === 0) return <p className="quiet">No row of this set has a source file.</p>;
  return (
    <div className="ev-scroll">
      <table className="grid compact ev-prov">
        <thead>
          <tr>
            <th>Row</th>
            <th>File</th>
            <th>Command</th>
            <th>Measured</th>
            <th>Fixtures digest</th>
          </tr>
        </thead>
        <tbody>
          {sourced.map((row) => (
            <tr key={row.arm}>
              <td>
                <code>{row.arm}</code> <KindMark row={row} />
              </td>
              <td className="mono">{row.provenance?.file}</td>
              <td className="mono">{row.provenance?.command}</td>
              <td>{row.provenance?.measured_on}</td>
              <td className="mono">{row.provenance?.fixtures_digest}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ---------------------------------------------------------------- scale run --
const SCALE_COMMAND = "python -m evaluation.run --entities 2000 --seed 7 --holdout 500 --out <file>";

function ScaleSection({ scale, loading }: { scale: Scale | null; loading: boolean }) {
  return (
    <section className="ev-set">
      <header className="ev-set-head">
        <h2>Scale run on generated data</h2>
        {scale?.report?.dataset && (
          <span className="ev-set-meta">
            {scale.report.dataset.profile && (
              <span>
                profile <code>{scale.report.dataset.profile}</code>
              </span>
            )}
            {isNum(scale.report.dataset.seed) && <span>seed {scale.report.dataset.seed}</span>}
            <span>{int(scale.report.dataset.records)} records</span>
            <span>{int(scale.report.dataset.businesses)} true businesses</span>
          </span>
        )}
      </header>
      {loading && !scale && <Loading />}
      {!loading && !scale && (
        <p className="quiet">
          No scale run is saved. Run: <code>{SCALE_COMMAND}</code>
        </p>
      )}
      {scale?.report && <ScaleView scale={scale} report={scale.report} />}
    </section>
  );
}

function ScaleView({ scale, report }: { scale: Scale; report: ScaleReport }) {
  return (
    <>
      <p className="ev-note">
        Generated synthetic documents ({report.dataset?.disclosure ?? "synthetic data"}), not the hand-written fixtures
        above and not real records. One run on one machine: it shows how the pipeline behaves at this size, not a
        benchmark of hardware or a result for other sizes.
      </p>
      <dl className="kv ev-scale-prov">
        <dt>Command</dt>
        <dd className="mono">{scale.command ?? DASH}</dd>
        <dt>Measured</dt>
        <dd>{scale.measured_at ?? DASH}</dd>
        <dt>Engine</dt>
        <dd className="mono">{scale.engine ?? DASH}</dd>
      </dl>
      <div className="ev-scale-grid">
        <Reduction report={report} />
        <Throughput report={report} />
        <Incremental report={report} />
        <ScaleQuality report={report} />
      </div>
    </>
  );
}

function Reduction({ report }: { report: ScaleReport }) {
  const exhaustive = report.blocking?.exhaustive_pairs ?? report.pipeline?.resolution?.exhaustive_pairs;
  const candidates = report.blocking?.candidate_pairs ?? report.pipeline?.resolution?.candidate_pairs;
  const ratio = report.blocking?.reduction_ratio;
  const completeness = report.blocking?.pair_completeness;
  const resolution = report.pipeline?.resolution;
  // Log scale: on a proportional axis the candidate bar would be thinner than a pixel.
  const top = isNum(exhaustive) && exhaustive > 1 ? Math.log10(exhaustive) : null;
  const logWidth = (v: unknown) => (top && isNum(v) && v >= 1 ? `${Math.max(0.6, (Math.log10(v) / top) * 100)}%` : "0%");
  return (
    <div className="ev-panel">
      <h3>Candidate comparison reduction</h3>
      <p className="ev-caption">
        Blocking decides which record pairs are scored at all. Bar lengths are on a log scale.
      </p>
      <div className="ev-logbars">
        <div className="ev-logrow">
          <span>All record pairs (never computed)</span>
          <span className="ev-track ev-track-plain">
            <span className="ev-fill ev-fill-ghost" style={{ width: logWidth(exhaustive) }} />
          </span>
          <span className="ev-num">{int(exhaustive)}</span>
        </div>
        <div className="ev-logrow">
          <span>Candidate pairs scored</span>
          <span className="ev-track ev-track-plain">
            <span className="ev-fill ev-fill-deterministic" style={{ width: logWidth(candidates) }} />
          </span>
          <span className="ev-num">{int(candidates)}</span>
        </div>
      </div>
      <dl className="ev-stats ev-stats-3">
        <Stat
          label="Reduction ratio"
          value={isNum(ratio) ? ratio.toFixed(6) : DASH}
          sub={
            isNum(exhaustive) && isNum(candidates) && candidates > 0
              ? `1 pair scored per ${formatInt(Math.round(exhaustive / candidates))} possible (all pairs ÷ candidates)`
              : undefined
          }
        />
        <Stat
          label="Pair completeness"
          value={isNum(completeness) ? completeness.toFixed(4) : DASH}
          sub={
            isNum(report.blocking?.true_pairs)
              ? `${int(report.blocking?.true_pairs_kept)} of ${int(report.blocking?.true_pairs)} true pairs kept as candidates`
              : undefined
          }
        />
        <Stat
          label="Blocks"
          value={int(resolution?.blocks)}
          sub={
            resolution
              ? `largest ${int(resolution.largest_block)}; ${int(resolution.skipped_oversized_blocks)} skipped for size`
              : undefined
          }
        />
      </dl>
    </div>
  );
}

const STAGE_LABELS: Record<string, string> = {
  load_s: "resolve: load",
  blocking_s: "resolve: block",
  scoring_s: "resolve: score",
  clustering_s: "resolve: cluster",
  write_s: "resolve: write",
};

function Throughput({ report }: { report: ScaleReport }) {
  const pipeline = report.pipeline;
  const stages: { key: string; label: string; seconds: number }[] = [];
  if (isNum(pipeline?.ingest?.seconds)) {
    stages.push({ key: "ingest", label: "ingest (extract + store)", seconds: pipeline.ingest.seconds });
  }
  const timings = pipeline?.resolution?.timings;
  if (timings && Object.keys(timings).length > 0) {
    for (const [key, value] of Object.entries(timings)) {
      if (isNum(value)) stages.push({ key, label: STAGE_LABELS[key] ?? `resolve: ${words(key)}`, seconds: value });
    }
  } else if (isNum(pipeline?.resolution?.seconds)) {
    stages.push({ key: "resolve", label: "resolve", seconds: pipeline.resolution.seconds });
  }
  if (isNum(pipeline?.reconciliation?.seconds)) {
    stages.push({ key: "reconcile", label: "reconcile", seconds: pipeline.reconciliation.seconds });
  }
  const sum = stages.reduce((total, stage) => total + stage.seconds, 0);
  const records = pipeline?.resolution?.records ?? pipeline?.ingest?.inserted;
  const total = pipeline?.total_seconds;
  const perSecond = (count: unknown, time: unknown) =>
    isNum(count) && isNum(time) && time > 0 ? formatInt(Math.round(count / time)) : null;
  const overall = perSecond(records, total);
  const ingestRate = perSecond(pipeline?.ingest?.inserted, pipeline?.ingest?.seconds);

  return (
    <div className="ev-panel">
      <h3>Processing throughput</h3>
      <p className="ev-caption">Batch pipeline, wall time by stage. Segment widths are proportional to seconds.</p>
      {stages.length === 0 ? (
        <p className="quiet">This report holds no stage timings.</p>
      ) : (
        <>
          <div className="ev-stages" role="img" aria-label="Pipeline time by stage">
            {stages.map((stage, index) => (
              <span
                key={stage.key}
                className={`ev-stage ev-stage-${index % 7}`}
                style={{ flexGrow: Math.max(stage.seconds, sum * 0.004) }}
                title={`${stage.label}: ${secs(stage.seconds)}`}
              />
            ))}
          </div>
          <ul className="ev-stage-key">
            {stages.map((stage, index) => (
              <li key={stage.key}>
                <i className={`ev-key ev-stage-${index % 7}`} />
                <span>{stage.label}</span>
                <span className="ev-num">{secs(stage.seconds)}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      <dl className="ev-stats ev-stats-3">
        <Stat label="Pipeline total" value={secs(total)} sub={`${int(records)} records in the batch`} />
        <Stat
          label="Whole pipeline"
          value={overall ? `${overall} records/s` : DASH}
          sub={overall ? "computed here: batch records ÷ total seconds" : "needs a record count and a time"}
        />
        <Stat
          label="Ingest alone"
          value={ingestRate ? `${ingestRate} records/s` : DASH}
          sub={ingestRate ? `computed here: records ÷ ingest seconds; ${int(pipeline?.ingest?.claims)} claims extracted` : undefined}
        />
      </dl>
    </div>
  );
}

function Incremental({ report }: { report: ScaleReport }) {
  const incremental = report.incremental;
  const latency = incremental?.latency_ms;
  const ms = (v: unknown) => (isNum(v) ? `${v.toFixed(1)} ms` : DASH);
  return (
    <div className="ev-panel">
      <h3>Incremental ingest</h3>
      {!incremental ? (
        <p className="quiet">This run withheld no records, so the incremental path was not measured.</p>
      ) : (
        <>
          <p className="ev-caption">
            {int(incremental.records)} records were withheld from the batch and ingested one at a time into the loaded
            database. Latency per document:
          </p>
          <dl className="ev-stats ev-stats-3">
            <Stat label="p50" value={ms(latency?.p50)} />
            <Stat label="p95" value={ms(latency?.p95)} />
            <Stat label="max" value={ms(latency?.max)} />
          </dl>
          {incremental.outcomes && (
            <p className="quiet">{outcomeText(incremental.outcomes)} (entities bridged by a new document counted separately).</p>
          )}
        </>
      )}
    </div>
  );
}

function ScaleQuality({ report }: { report: ScaleReport }) {
  const er = report.entity_resolution;
  const facts = report.reconciliation?.overall;
  const evidence = report.evidence;
  const parts: { key: string; label: string; value: number; className: string }[] = facts
    ? [
        { key: "correct", label: "correct", value: facts.correct ?? 0, className: "ev-seg-correct" },
        { key: "wrong", label: "wrong", value: facts.wrong ?? 0, className: "ev-seg-wrong" },
        { key: "unresolved", label: "unresolved (abstained)", value: facts.unresolved ?? 0, className: "ev-seg-abstained" },
        { key: "insufficient", label: "insufficient evidence (abstained)", value: facts.insufficient ?? 0, className: "ev-seg-abstained2" },
        { key: "missing", label: "no verdict published", value: facts.missing ?? 0, className: "ev-seg-missing" },
      ]
    : [];
  const total = parts.reduce((sum, part) => sum + part.value, 0);
  return (
    <div className="ev-panel">
      <h3>Accuracy of this run</h3>
      <p className="ev-caption">Scored against the generator's truth, after both the batch and the incremental path.</p>
      {er ? (
        <div className="ev-logbars">
          <div className="ev-logrow">
            <span>Pairwise precision</span>
            {isNum(er.pairwise_precision) ? <RatioBar value={er.pairwise_precision} kind="deterministic" /> : <span>{DASH}</span>}
          </div>
          <div className="ev-logrow">
            <span>Pairwise recall</span>
            {isNum(er.pairwise_recall) ? <RatioBar value={er.pairwise_recall} kind="deterministic" /> : <span>{DASH}</span>}
          </div>
        </div>
      ) : (
        <p className="quiet">This report holds no entity-resolution score.</p>
      )}
      <dl className="ev-stats ev-stats-3">
        <Stat
          label="False-merge pairs"
          value={int(er?.false_merge_pairs)}
          tone={isNum(er?.false_merge_pairs) && er.false_merge_pairs > 0 ? "bad" : undefined}
        />
        <Stat label="Split businesses" value={int(er?.split_businesses)} sub={`of ${int(er?.true_businesses)}`} />
        <Stat
          label="Published values correct"
          value={isNum(facts?.resolution_precision) ? facts.resolution_precision.toFixed(4) : DASH}
          sub={isNum(facts?.coverage) ? `coverage ${facts.coverage.toFixed(3)}` : undefined}
        />
      </dl>
      {total > 0 && (
        <span className="ev-facts ev-facts-wide">
          <span className="ev-facts-bar">
            {parts.map((part) => (
              <span key={part.key} className={part.className} style={{ width: `${(part.value / total) * 100}%` }} />
            ))}
          </span>
          <span className="ev-facts-key">
            {parts.map((part) => (
              <span key={part.key} className={part.key === "wrong" && part.value > 0 ? "ev-bad" : ""}>
                <i className={`ev-key ${part.className}`} />
                {formatInt(part.value)} {part.label}
              </span>
            ))}
          </span>
        </span>
      )}
      {evidence && (
        <p className="quiet">
          Evidence invariants on the stored data: {int(evidence.claims)} claims, {int(evidence.claims_with_broken_span)}{" "}
          with a broken span, {int(evidence.resolved_without_supporting_claim)} resolved without a supporting claim.
        </p>
      )}
    </div>
  );
}
