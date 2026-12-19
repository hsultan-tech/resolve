// The investigation workspace: one case on one screen.
//
//   left    the execution timeline of the selected run (stored events)
//   centre  the entity and evidence graph, and under it proposal -> verifier -> record
//   right   the inspector for whatever is selected in the graph
//
// The workspace stores no outcome. Which step of the scenario is done, how many
// entities exist, what a run proposed and what the verifier decided are all
// read from the API on every refresh; the scenario's documents come from
// GET /demo/scenario (inputs only). Against an API without that route the same
// screen works on any queued case.
import { ReactNode, useEffect, useMemo, useRef, useState } from "react";
import "./workspace.css";
import { api, Availability, Case, DemoScenario, IngestResult, Investigation, ProposalEvidence, Usage } from "../api";
import { useLoad, useTrace } from "../hooks";
import { EntityNames } from "../names";
import { Inspector } from "./Inspector";
import { crossLinks, SceneEntity, SceneGraph, Selection } from "./SceneGraph";
import { describeStartFailure } from "./start";
import { recordsRead, Timeline } from "./Timeline";
import { VerificationPanel } from "./Verification";
import { asArray, ErrorNote, formatDuration, formatInt, OutcomeBadge, RunSource, usd } from "./ui";

// ------------------------------------------------------------------- focus --
/** What the workspace is looking at: the entities found by a name search, or the entities of one case. */
interface Focus {
  key: string;
  label: string;
  note?: string;
  search?: string;
  ids?: number[];
  story?: boolean; // the three-step scenario
}

const caseKey = (c: Case) => `case:${c.kind}:${c.entity_a}:${c.entity_b ?? ""}:${c.reconciliation_id ?? ""}`;
const caseIds = (c: Case) => (c.entity_b === null ? [c.entity_a] : [c.entity_a, c.entity_b]);

function caseLabel(c: Case, names: EntityNames): string {
  const name = (id: number) => names.byId.get(id) ?? `entity ${id}`;
  return c.kind === "identity" && c.entity_b !== null
    ? `Identity · ${name(c.entity_a)} (${c.entity_a}) and ${name(c.entity_b)} (${c.entity_b})`
    : `Value conflict · ${name(c.entity_a)} (${c.entity_a}), fact #${c.reconciliation_id}`;
}

function focusOptions(demo: DemoScenario | null, cases: Case[], runs: Investigation[], names: EntityNames): Focus[] {
  if (demo) {
    const options: Focus[] = [{ key: "story", label: demo.business, search: demo.search, story: true }];
    if (demo.counterexample) {
      options.push({ key: "counter", label: demo.counterexample.business, search: demo.counterexample.search, note: demo.counterexample.note });
    }
    return options;
  }
  const seen = new Map<string, Focus>();
  for (const c of [...cases, ...runs.map((r) => r.subject)]) {
    if (!seen.has(caseKey(c))) seen.set(caseKey(c), { key: caseKey(c), label: caseLabel(c, names), ids: caseIds(c) });
  }
  return [...seen.values()];
}

async function loadScene(focus: Focus | null): Promise<SceneEntity[]> {
  if (!focus) return [];
  const ids = focus.search ? (await api.entities(focus.search, 20)).map((e) => e.id) : (focus.ids ?? []);
  const loaded = await Promise.all(
    ids.map(async (id): Promise<SceneEntity | null> => {
      try {
        const [entity, facts, graph] = await Promise.all([api.entity(id), api.entityReconciliations(id), api.entityGraph(id).catch(() => null)]);
        return { entity, facts, graph };
      } catch {
        return null; // the entity no longer exists (merged into another one)
      }
    }),
  );
  return loaded.filter((s): s is SceneEntity => s !== null);
}

// --------------------------------------------------------------- workspace --
export function Workspace({ names, onChanged }: { names: EntityNames; onChanged: () => void }) {
  const [version, setVersion] = useState(0);
  const refresh = () => {
    setVersion((v) => v + 1);
    onChanged();
  };

  const scenario = useLoad(api.demoScenario, []);
  const availability = useLoad(api.availability, [version]);
  const usage = useLoad(api.usage, [version]);
  const queue = useLoad(() => api.queue(50), [version]);
  const runs = useLoad(() => api.investigations(200), [version]);
  const demoKnown = scenario.data !== null || scenario.error !== null;

  const options = useMemo(
    () => (demoKnown ? focusOptions(scenario.data, queue.data?.cases ?? [], runs.data ?? [], names) : []),
    [demoKnown, scenario.data, queue.data, runs.data, names],
  );
  const [focusKey, setFocusKey] = useState<string | null>(null);
  const focus = options.find((o) => o.key === focusKey) ?? options[0] ?? null;
  const scene = useLoad(() => loadScene(focus), [focus?.key, version]);
  const entities = useMemo(() => scene.data ?? [], [scene.data]);
  const ids = useMemo(() => new Set(entities.map((s) => s.entity.id)), [entities]);

  // Cases and runs of this focus.
  const touches = (c: Case) =>
    focus?.search ? ids.has(c.entity_a) || (c.entity_b !== null && ids.has(c.entity_b)) : focus !== null && caseKey(c) === focus.key;
  const openCases = (queue.data?.cases ?? []).filter(touches);
  const focusRuns = useMemo(
    () => (runs.data ?? []).filter((r) => touches(r.subject)).sort((a, b) => a.id - b.id),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [runs.data, ids, focus?.key],
  );

  const [picked, setPicked] = useState<number | null>(null);
  const runId = focusRuns.some((r) => r.id === picked) ? picked : (focusRuns[focusRuns.length - 1]?.id ?? null);
  const trace = useTrace(runId);
  const run = trace.investigation;

  // When a run finishes on the server, read the state it left behind.
  const wasRunning = useRef<number | null>(null);
  useEffect(() => {
    if (!run) return;
    if (run.status === "running") wasRunning.current = run.id;
    else if (wasRunning.current === run.id) {
      wasRunning.current = null;
      refresh();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [run?.id, run?.status]);

  const [selection, setSelection] = useState<Selection>(null);
  useEffect(() => setSelection(null), [focus?.key]);

  // ---- the scenario's steps, derived from stored state --------------------
  const demo = focus?.story ? scenario.data : null;
  const evidence = demo?.new_evidence ?? null;
  const ingested = evidence
    ? (entities.flatMap((s) => s.entity.records).find((r) => r.external_id === evidence.external_id && r.source_system === evidence.source_system) ?? null)
    : null;
  // Which records each run had in scope, from its stored `case_opened` event.
  const scopes = useLoad(async () => {
    const out = new Map<number, number[]>();
    if (!demo) return out;
    await Promise.all(
      focusRuns.map(async (r) => {
        const opened = (await api.events(r.id)).find((e) => e.type === "case_opened");
        out.set(r.id, asArray(opened?.payload.records_in_scope).map(Number));
      }),
    );
    return out;
  }, [demo !== null, focusRuns.map((r) => `${r.id}:${r.status}`).join(",")]);
  const identityRuns = focusRuns.filter((r) => r.kind === "identity");
  const sawNew = (r: Investigation) => ingested !== null && (scopes.data?.get(r.id) ?? []).includes(ingested.id);
  const before = identityRuns.filter((r) => !sawNew(r));
  const after = identityRuns.filter(sawNew);
  const firstRun = before[before.length - 1] ?? null;
  const secondRun = after[after.length - 1] ?? null;
  const identityCase = openCases.find((c) => c.kind === "identity") ?? null;
  const step = !demo ? 0 : secondRun && secondRun.status !== "running" ? 4 : ingested ? 3 : firstRun && firstRun.status !== "running" ? 2 : 1;

  // ---- actions --------------------------------------------------------------
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [armed, setArmed] = useState<string | null>(null); // a paid run waits for a second click
  const [ingest, setIngest] = useState<IngestResult | null>(null);
  const live = availability.data?.available === true && availability.data.scripted === false;
  const canStart = availability.data?.available === true;

  async function start(c: Case) {
    const key = caseKey(c);
    if (live && armed !== key) {
      setArmed(key);
      return;
    }
    setArmed(null);
    setBusy(key);
    setProblem(null);
    try {
      const started = await api.startInvestigation(c);
      wasRunning.current = started.id;
      setPicked(started.id);
      setSelection(null);
      refresh();
    } catch (failure) {
      setProblem(describeStartFailure(failure));
      refresh();
    } finally {
      setBusy(null);
    }
  }

  async function ingestEvidence() {
    if (!evidence) return;
    setBusy("ingest");
    setProblem(null);
    try {
      const result = await api.addRecord(evidence);
      setIngest(result);
      setSelection({ kind: "record", id: result.record_id });
      refresh();
    } catch (failure) {
      setProblem(`Not ingested. ${failure instanceof Error ? failure.message : String(failure)}`);
    } finally {
      setBusy(null);
    }
  }

  // ---- what the graph marks, from the selected run ---------------------------
  const read = useMemo(() => recordsRead(trace.events), [trace.events]);
  const cited = useMemo(() => new Set((run?.proposal?.evidence ?? []).filter((e) => e.accepted).map((e) => e.record_id)), [run]);
  const conflicted = useMemo(() => {
    const out = new Set<number>();
    for (const s of entities) {
      for (const fact of s.facts) {
        if (fact.status !== "UNRESOLVED") continue;
        for (const claim of [...fact.supporting, ...fact.conflicting]) out.add(claim.record_id);
      }
    }
    return out;
  }, [entities]);
  const focusFact = run?.subject.kind === "claim" ? run.subject.reconciliation_id : (openCases.find((c) => c.kind === "claim")?.reconciliation_id ?? null);

  const openEvidence = (e: ProposalEvidence) => setSelection({ kind: "record", id: e.record_id, start: e.span_start, end: e.span_start + e.quote.length });
  const openRecord = (id: number, start?: number, end?: number) => setSelection({ kind: "record", id, start, end });

  // Without the API there is nothing to show: say so instead of an empty case.
  const apiError = queue.error ?? runs.error ?? availability.error;

  const documents = entities.reduce((n, s) => n + s.entity.records.length, 0);
  const undecided = crossLinks(entities).reduce((n, l) => n + (l.decision === "possible" ? l.count : 0), 0);

  return (
    <div className="ws">
      <header className="ws-head">
        <div className="ws-title">
          {options.length > 1 ? (
            <select className="ws-case" value={focus?.key ?? ""} onChange={(e) => setFocusKey(e.target.value)} aria-label="Case">
              {options.map((o) => (
                <option key={o.key} value={o.key}>
                  {o.label}
                </option>
              ))}
            </select>
          ) : (
            <h1>{focus?.label ?? "Investigation workspace"}</h1>
          )}
          <span className="ws-question">{question(entities.length, openCases)}</span>
        </div>
        <div className="ws-metrics">
          <Metric label="Entities" value={scene.data ? entities.length : "—"} />
          <Metric label="Documents" value={scene.data ? documents : "—"} />
          <Metric label="Undecided pairs" value={scene.data ? undecided : "—"} tone={undecided > 0 ? "warn" : undefined} />
          <Metric label="Runs" value={focusRuns.length} />
          <BudgetMetric usage={usage.data} />
        </div>
      </header>

      {demo ? (
        <div className="ws-steps">
          <Step
            n={1}
            state={step > 1 ? "done" : "current"}
            title="Investigate the open question"
            detail={
              firstRun ? (
                <button className="linkish" onClick={() => setPicked(firstRun.id)}>
                  run #{firstRun.id} · {firstRun.status === "running" ? "running" : (firstRun.outcome ?? "no outcome")}
                </button>
              ) : step > 1 ? (
                "not run before the new document arrived"
              ) : identityCase ? (
                "two entities, one name, no shared identifier"
              ) : (
                "no open identity case in the queue"
              )
            }
          />
          <Step
            n={2}
            state={step > 2 ? "done" : step === 2 ? "current" : "todo"}
            title="Ingest the registry filing"
            detail={
              ingested ? (
                <button className="linkish" onClick={() => setSelection({ kind: "record", id: ingested.id })}>
                  record {ingested.id} stored
                  {ingest && ingest.record_id === ingested.id ? ` · compared with ${ingest.candidates_compared} candidates · joined entity ${ingest.entity_id}` : ""}
                </button>
              ) : (
                <button className="linkish" onClick={() => setSelection({ kind: "pending" })}>
                  {evidence?.external_id} · not in the database
                </button>
              )
            }
          />
          <Step
            n={3}
            state={step > 3 ? "done" : step === 3 ? "current" : "todo"}
            title="Investigate again"
            detail={
              secondRun ? (
                <button className="linkish" onClick={() => setPicked(secondRun.id)}>
                  run #{secondRun.id} · {secondRun.status === "running" ? "running" : (secondRun.outcome ?? "no outcome")}
                </button>
              ) : (
                "with the new document in scope"
              )
            }
          />
          <div className="ws-action">
            {step === 1 || step === 3 ? (
              <StartButton
                label={step === 1 ? "Run investigation" : "Run investigation again"}
                target={identityCase}
                busy={busy}
                armed={armed}
                availability={availability.data}
                onStart={start}
                onDisarm={() => setArmed(null)}
              />
            ) : step === 2 ? (
              <button className="primary" disabled={busy !== null} onClick={ingestEvidence}>
                {busy === "ingest" ? "Ingesting…" : "Ingest filing"}
              </button>
            ) : (
              <span className="ws-done" title="Reload the scenario with: python -m demo.load">
                Scenario complete · reset with <code>python -m demo.load</code>
              </span>
            )}
          </div>
        </div>
      ) : (
        <div className="ws-steps ws-cases">
          {focus?.note && <span className="ws-note">{focus.note}</span>}
          {!focus && demoKnown && !apiError && <span className="ws-note">No case is queued and no run is stored. Add evidence or load data to begin.</span>}
          {apiError && (
            <span className="ws-note">
              The API did not answer, so no case can be shown. Start it (<code>python -m demo.serve --adapter rule-based</code>) and reload this page.
            </span>
          )}
          {focus && openCases.length === 0 && <span className="ws-note">No question about this case is open in the queue.</span>}
          {openCases.map((c) => (
            <div key={caseKey(c)} className="ws-opencase">
              <span>{c.kind === "identity" ? `Are entity ${c.entity_a} and entity ${c.entity_b} the same business?` : `Which value is right for fact #${c.reconciliation_id} of entity ${c.entity_a}?`}</span>
              <StartButton label="Investigate" target={c} busy={busy} armed={armed} availability={availability.data} onStart={start} onDisarm={() => setArmed(null)} />
            </div>
          ))}
        </div>
      )}

      {apiError && (
        <div className="ws-problem" role="alert">
          <span>Cannot reach the API: {apiError}</span>
          <button className="ghost" onClick={refresh}>
            Retry
          </button>
        </div>
      )}
      {problem && (
        <div className="ws-problem" role="alert">
          <span>{problem}</span>
          <button className="ghost" onClick={() => setProblem(null)}>
            Dismiss
          </button>
        </div>
      )}
      {!canStart && availability.data && !apiError && (
        <div className="ws-problem ws-warn">
          <span>
            No model is configured, so investigations cannot be started ({availability.data.reason ?? "no reason given"}). Nothing is simulated in
            its place; stored runs can still be read.
          </span>
        </div>
      )}

      <div className="ws-body">
        <section className="ws-panel ws-timeline" aria-label="Execution timeline">
          <header className="ws-panel-head">
            <h2>Execution</h2>
            <div className="ws-runs">
              {focusRuns.map((r) => (
                <button key={r.id} className={`ws-run${r.id === runId ? " on" : ""} o-${r.status === "running" ? "running" : (r.outcome ?? "none")}`} onClick={() => setPicked(r.id)}>
                  #{r.id}
                  <span>{r.status === "running" ? "running" : (r.outcome ?? "—")}</span>
                </button>
              ))}
            </div>
          </header>
          {run && <RunSummary run={run} events={trace.events.length} polling={trace.polling} />}
          <div className="ws-scroll">
            {trace.error && <ErrorNote message={trace.error} />}
            {trace.stalled && <p className="notice notice-warn">This run never completed. Polling has stopped; the events below are everything that was stored.</p>}
            {run?.validation?.error && <p className="error-note">The run failed before a verdict: {run.validation.error}</p>}
            {runId === null ? (
              <p className="empty">
                <strong>No run yet</strong>
                Start an investigation to see each model turn, tool call and verifier check here as the server stores it.
              </p>
            ) : (
              <Timeline key={runId} events={trace.events} live={trace.polling} run={run} onOpenRecord={openRecord} />
            )}
          </div>
        </section>

        <div className="ws-centre">
          <section className="ws-panel ws-graph" aria-label="Entity and evidence graph">
            <header className="ws-panel-head">
              <h2>Entities and evidence</h2>
              <Legend />
            </header>
            <div className="ws-scroll ws-graph-scroll">
              {scene.error && <ErrorNote message={scene.error} />}
              {scenario.error && !focus && queue.data && !apiError && <EmptyGraph />}
              {apiError && !scene.data && <p className="empty">Nothing is loaded. The graph is drawn only from live API responses.</p>}
              {scene.data && entities.length === 0 && focus && (
                <p className="empty">
                  <strong>No entity found for “{focus.search ?? focus.label}”</strong>
                  {focus.story ? "Load the scenario first: python -m demo.load" : "The entities of this case no longer exist."}
                </p>
              )}
              {entities.length > 0 && (
                <SceneGraph
                  scene={entities}
                  pending={evidence && !ingested ? evidence : null}
                  read={read}
                  cited={cited}
                  conflicted={conflicted}
                  running={trace.polling}
                  runLabel={run ? `run #${run.id}` : null}
                  selection={selection}
                  onSelect={setSelection}
                />
              )}
            </div>
          </section>
          <section className="ws-panel ws-verify" aria-label="Verification">
            <VerificationPanel run={run} onOpenEvidence={openEvidence} />
          </section>
        </div>

        <section className="ws-panel ws-inspector" aria-label="Inspector">
          <header className="ws-panel-head">
            <h2>{selection === null ? "Case facts" : selection.kind === "record" || selection.kind === "pending" ? "Source document" : selection.kind === "entity" ? "Entity" : selection.kind === "pair" ? "Pair scores" : "Verified link"}</h2>
            {selection !== null && (
              <button className="ghost" onClick={() => setSelection(null)}>
                Case facts
              </button>
            )}
          </header>
          <div className="ws-scroll">
            <Inspector scene={entities} selection={selection} pending={evidence && !ingested ? evidence : null} run={run} focusFact={focusFact} onSelect={setSelection} />
          </div>
        </section>
      </div>
    </div>
  );
}

function question(entityCount: number, open: Case[]): string {
  const identity = open.filter((c) => c.kind === "identity").length;
  const claims = open.filter((c) => c.kind === "claim").length;
  const parts: string[] = [];
  if (identity > 0) parts.push(`${identity} open identity question${identity === 1 ? "" : "s"}`);
  if (claims > 0) parts.push(`${claims} open value conflict${claims === 1 ? "" : "s"}`);
  if (parts.length === 0) parts.push("no open question");
  return `${entityCount} ${entityCount === 1 ? "entity" : "entities"} · ${parts.join(" · ")}`;
}

// ------------------------------------------------------------------ pieces --
function Metric({ label, value, tone }: { label: string; value: ReactNode; tone?: string }) {
  return (
    <div className={`ws-metric${tone ? ` t-${tone}` : ""}`}>
      <span>{label}</span>
      <b>{value}</b>
    </div>
  );
}

function BudgetMetric({ usage }: { usage: Usage | null }) {
  if (!usage) return <Metric label="Inference spend" value="—" />;
  const { budget } = usage;
  const exhausted = budget.remaining_usd !== null && budget.remaining_usd <= 0;
  return (
    <div className={`ws-metric${exhausted ? " t-bad" : ""}`} title="Estimated from list prices; scripted runs cost nothing">
      <span>Inference spend{exhausted ? " · budget used up" : ""}</span>
      <b>
        {usd(budget.spent_usd, 4)}
        <i> of {usd(budget.limit_usd)}</i>
      </b>
    </div>
  );
}

function Step(props: { n: number; state: "done" | "current" | "todo"; title: string; detail: ReactNode }) {
  return (
    <div className={`ws-step s-${props.state}`} aria-current={props.state === "current" ? "step" : undefined}>
      <span className="ws-step-n">{props.state === "done" ? <TickSmall /> : props.n}</span>
      <div>
        <div className="ws-step-title">{props.title}</div>
        <div className="ws-step-detail">{props.detail}</div>
      </div>
    </div>
  );
}

const TickSmall = () => (
  <svg width="10" height="10" viewBox="0 0 10 10" aria-label="done">
    <path d="M2 5.2 4.2 7.4 8 3" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);

/** Start one investigation. A real model costs money, so a live server asks for a second click. */
function StartButton(props: {
  label: string;
  target: Case | null;
  busy: string | null;
  armed: string | null;
  availability: Availability | null;
  onStart: (c: Case) => void;
  onDisarm: () => void;
}) {
  const { target, availability } = props;
  if (!target) return <span className="ws-done">No open case in the queue for this step</span>;
  const key = caseKey(target);
  const isArmed = props.armed === key;
  return (
    <>
      {isArmed && (
        <button className="ghost" onClick={props.onDisarm}>
          Cancel
        </button>
      )}
      <button
        className="primary"
        disabled={availability?.available !== true || props.busy !== null}
        title={availability?.available ? "POST /investigations" : "No model is configured"}
        onClick={() => props.onStart(target)}
      >
        {props.busy === key ? "Starting…" : isArmed ? `Confirm: call ${availability?.model ?? "the model"} (costs money)` : props.label}
      </button>
    </>
  );
}

function RunSummary({ run, events, polling }: { run: Investigation; events: number; polling: boolean }) {
  const cache = (run.cache_read_tokens ?? 0) + (run.cache_write_tokens ?? 0);
  return (
    <div className="ws-runsum">
      <div className="ws-runsum-top">
        <RunSource run={run} />
        <OutcomeBadge outcome={run.outcome} status={run.status} />
        <a href={`#/investigations/${run.id}`} className="ws-runsum-link">
          full trace
        </a>
      </div>
      <div className="runstats">
        <span>
          latency <b>{formatDuration(run.latency_ms)}</b>
        </span>
        <span>
          turns <b>{run.steps}</b>
        </span>
        <span>
          tool calls <b>{run.tool_calls}</b>
        </span>
        <span>
          tokens{" "}
          <b>
            {formatInt(run.input_tokens)} in / {formatInt(run.output_tokens)} out
          </b>
        </span>
        {cache > 0 && (
          <span>
            cache <b>{formatInt(cache)}</b>
          </span>
        )}
        <span>
          cost <b>{run.cost_usd === null ? (run.scripted ? "none (no model)" : "not available") : usd(run.cost_usd, 4)}</b>
        </span>
        <span>
          {events} events{polling ? " · polling" : ""}
        </span>
      </div>
    </div>
  );
}

function Legend() {
  return (
    <ul className="ws-legend">
      <li>
        <i className="lg lg-tree" /> held by entity
      </li>
      <li>
        <i className="lg lg-possible" /> undecided
      </li>
      <li>
        <i className="lg lg-verified" /> verified link
      </li>
    </ul>
  );
}

function EmptyGraph() {
  return (
    <p className="empty">
      <strong>Nothing to investigate yet</strong>
      The queue holds no case and no run is stored. Load data (<code>python -m demo.load</code>) or add a document under Evidence.
    </p>
  );
}
