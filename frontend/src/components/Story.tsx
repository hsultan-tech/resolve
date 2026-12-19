// The guided investigation: one continuous, evolving picture of one case, for
// someone who has never heard of entity resolution.
//
//   fragmented   two identities, their documents, one unresolved question
//   running      the stored events of a run, shown one understandable step at a time
//   abstained    not enough evidence: both identities stay
//   evidence     a new filing has been ingested and can be read
//   resolved     proposal accepted by the verifier: the API now holds one identity
//
// The page stores no outcome. The phase is derived from what the API holds
// (entities, queue, runs and their events); the only thing this page adds is
// pacing: a finished run's stored events are revealed in order at reading
// speed, and the canvas is re-read from the API only after the last one.
// The same data, unpaced and in full, is the engineering console (#/workspace).
import { ReactNode, useEffect, useMemo, useRef, useState } from "react";
import "./story.css";
import { api, Availability, Case, IngestResult, Investigation, ProposalEvidence, RecordIn, RecordOut } from "../api";
import { useLoad, useTrace } from "../hooks";
import { SceneEntity, SourceGlyph, verifiedLinks } from "./SceneGraph";
import { describeStartFailure } from "./start";
import { Bond, Pick, StoryCanvas } from "./StoryCanvas";
import {
  Beat,
  checkWords,
  comparedSignals,
  crossMentions,
  cut,
  decisionWords,
  dwell,
  Face,
  faceOf,
  formerIdentities,
  longDate,
  pairSignals,
  Signal,
  Span,
  toBeats,
  yearsOf,
} from "./storyModel";
import { asArray, asNumber, formatDuration, pretty, RunSource, ScriptedBadge } from "./ui";

type Phase = "loading" | "empty" | "fragmented" | "running" | "abstained" | "evidence" | "resolved" | "declined" | "failed";

const caseKey = (c: Case) => `case:${c.kind}:${c.entity_a}:${c.entity_b ?? ""}`;

async function loadScene(search: string | null, fallback: Case | null): Promise<SceneEntity[]> {
  const ids = search
    ? (await api.entities(search, 20)).map((e) => e.id)
    : fallback
      ? [fallback.entity_a, ...(fallback.entity_b === null ? [] : [fallback.entity_b])]
      : [];
  const loaded = await Promise.all(
    ids.map(async (id): Promise<SceneEntity | null> => {
      try {
        const [entity, facts, graph] = await Promise.all([api.entity(id), api.entityReconciliations(id), api.entityGraph(id).catch(() => null)]);
        return { entity, facts, graph };
      } catch {
        return null; // merged into another identity
      }
    }),
  );
  return loaded.filter((s): s is SceneEntity => s !== null);
}

/** Reveal the beats of a run one at a time. Off: everything stored is shown at once. */
function usePlayback(beats: Beat[], runId: number | null, on: boolean): number {
  const [state, setState] = useState({ runId, shown: 0 });
  const shown = state.runId === runId ? state.shown : 0;
  useEffect(() => {
    if (!on || shown >= beats.length) return;
    const previous = beats[shown - 1];
    const timer = window.setTimeout(() => setState({ runId, shown: shown + 1 }), previous ? dwell(previous) : 300);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [on, shown, beats.length, runId]);
  return on ? Math.min(shown, beats.length) : beats.length;
}

// ------------------------------------------------------------------- story --
export function Story({ onChanged }: { onChanged: () => void }) {
  const [version, setVersion] = useState(0); // queue, runs, availability
  const [sceneVersion, setSceneVersion] = useState(0); // the identities on the canvas
  const scenario = useLoad(api.demoScenario, []);
  const availability = useLoad(api.availability, [version]);
  const queue = useLoad(() => api.queue(50), [version]);
  const runs = useLoad(() => api.investigations(200), [version]);
  const demoKnown = scenario.data !== null || scenario.error !== null;
  const demo = scenario.data;

  // Without the demo route: the first open identity question, or the latest investigated one.
  const [fallback, setFallback] = useState<Case | null>(null);
  useEffect(() => {
    if (fallback || !demoKnown || demo || !queue.data || !runs.data) return;
    const open = queue.data.cases.find((c) => c.kind === "identity");
    const past = [...runs.data].sort((a, b) => b.id - a.id).find((r) => r.kind === "identity")?.subject;
    if (open ?? past) setFallback(open ?? past ?? null);
  }, [fallback, demoKnown, demo, queue.data, runs.data]);

  const search = demo?.search ?? null;
  const focusKey = search ? `q:${search}` : fallback ? caseKey(fallback) : null;
  const scene = useLoad(() => loadScene(search, fallback), [focusKey, sceneVersion]);
  const entities = useMemo(() => scene.data ?? [], [scene.data]);
  const idList = entities.map((s) => s.entity.id).join(",");
  const faces = useMemo(() => new Map<number, Face>(entities.map((s) => [s.entity.id, faceOf(s)])), [entities]);

  const touches = (c: Case) => {
    if (c.kind !== "identity") return false;
    if (search) return entities.some((s) => s.entity.id === c.entity_a || s.entity.id === c.entity_b);
    return fallback !== null && caseKey(c) === caseKey(fallback);
  };
  const openCase = (queue.data?.cases ?? []).find(touches) ?? null;
  const listed = useMemo(
    () => (runs.data ?? []).filter((r) => touches(r.subject)).sort((a, b) => a.id - b.id),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [runs.data, idList, focusKey],
  );

  // ---- the run being shown ---------------------------------------------------
  const [started, setStarted] = useState<number | null>(null);
  const activeId = started ?? listed[listed.length - 1]?.id ?? null;
  const trace = useTrace(activeId);
  const run = trace.investigation?.id === activeId ? trace.investigation : null;
  const caseRuns = useMemo(() => {
    const merged = listed.map((r) => (run && r.id === run.id ? run : r));
    if (run && !merged.some((r) => r.id === run.id) && touches(run.subject)) merged.push(run);
    return merged;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [listed, run]);

  const beats = useMemo(() => (run ? toBeats(trace.events) : []), [run, trace.events]);
  const reducedMotion = useMemo(() => window.matchMedia("(prefers-reduced-motion: reduce)").matches, []);
  // A run is paced when it was started here, or seen running here.
  const [pacing, setPacing] = useState<number | null>(null);
  useEffect(() => {
    if (run?.status === "running" && pacing !== run.id) setPacing(run.id);
  }, [run?.id, run?.status, pacing]);
  const paced = pacing !== null && pacing === activeId;
  const shown = usePlayback(beats, activeId, paced && !reducedMotion);
  const serverDone = run !== null && run.status !== "running";
  const playing = paced && !(serverDone && shown >= beats.length);
  const visible = playing ? beats.slice(0, shown) : beats;
  const current = playing ? (visible[visible.length - 1] ?? null) : null;

  const refreshLists = () => {
    setVersion((v) => v + 1);
    onChanged();
  };
  const refreshAll = () => {
    setSceneVersion((v) => v + 1);
    refreshLists();
  };

  // The last stored event has been shown: now read what the run left behind.
  const [celebrated, setCelebrated] = useState<number | null>(null);
  useEffect(() => {
    if (!paced || !serverDone || shown < beats.length) return;
    if (run?.outcome === "applied") setCelebrated(run.id);
    setPacing(null);
    refreshAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [paced, serverDone, shown, beats.length]);

  // ---- where the case stands, from stored state --------------------------------
  const evidence = demo?.new_evidence ?? null;
  const ingested = evidence
    ? (entities.flatMap((s) => s.entity.records.map((r) => ({ record: r, entityId: s.entity.id }))).find((x) => x.record.external_id === evidence.external_id && x.record.source_system === evidence.source_system) ?? null)
    : null;
  const scopes = useLoad(async () => {
    const out = new Map<number, number[]>();
    if (!evidence) return out;
    await Promise.all(
      listed.map(async (r) => {
        const opened = (await api.events(r.id)).find((e) => e.type === "case_opened");
        out.set(r.id, asArray(opened?.payload.records_in_scope).map(Number));
      }),
    );
    return out;
  }, [evidence !== null, listed.map((r) => `${r.id}:${r.status}`).join(",")]);
  const scopeOf = (r: Investigation): number[] | null => {
    if (r.id === activeId) {
      const opened = beats.find((b) => b.kind === "opened");
      if (opened?.kind === "opened") return opened.records;
    }
    return scopes.data?.get(r.id) ?? null;
  };
  const completed = caseRuns.filter((r) => r.status !== "running");
  const lastRun = completed[completed.length - 1] ?? null;
  const lastScope = lastRun ? (scopeOf(lastRun) ?? (scopes.error ? [] : null)) : null;
  const sawNew = ingested !== null && lastScope !== null && lastScope.includes(ingested.record.id);
  const inFlight = playing || caseRuns.some((r) => r.status === "running");
  const stuck = trace.error ? `The run could not be followed: ${trace.error}` : trace.stalled ? "This run started more than four minutes ago and has not stored a result." : null;
  const apiError = queue.error ?? runs.error ?? availability.error ?? scene.error;

  let phase: Phase;
  if (!demoKnown || !scene.data || !runs.data || (lastRun !== null && evidence !== null && lastScope === null)) phase = "loading";
  else if (entities.length === 0) phase = "empty";
  else if (inFlight) phase = "running";
  else if (!lastRun) phase = ingested ? "evidence" : "fragmented";
  else if (ingested && !sawNew) phase = "evidence";
  else phase = lastRun.outcome === "applied" ? "resolved" : lastRun.outcome === "rejected" ? "declined" : lastRun.outcome === "abstained" ? "abstained" : "failed";
  const secondLook = ingested !== null;

  // ---- actions -----------------------------------------------------------------
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [armed, setArmed] = useState(false); // a paid run waits for a second click
  const [ingest, setIngest] = useState<IngestResult | null>(null);
  const [pick, setPick] = useState<Pick>(null);
  const live = availability.data?.available === true && availability.data.scripted === false;

  async function start() {
    if (!openCase) return;
    if (live && !armed) {
      setArmed(true);
      return;
    }
    setArmed(false);
    setBusy("start");
    setProblem(null);
    try {
      const begun = await api.startInvestigation(openCase);
      setStarted(begun.id);
      setPacing(begun.id);
      setPick(null);
      refreshLists();
    } catch (failure) {
      setProblem(describeStartFailure(failure));
      refreshLists();
    } finally {
      setBusy(null);
    }
  }

  async function addEvidence() {
    if (!evidence) return;
    setBusy("ingest");
    setProblem(null);
    try {
      const result = await api.addRecord(evidence);
      setIngest(result);
      setPick(null);
      refreshAll();
    } catch (failure) {
      setProblem(`The filing was not added. ${failure instanceof Error ? failure.message : String(failure)}`);
    } finally {
      setBusy(null);
    }
  }

  // ---- what the canvas shows, from the visible beats ------------------------------
  const read = useMemo(() => new Set(visible.flatMap((b) => (b.kind === "read" ? [b.recordId] : []))), [visible]);
  const cited = useMemo(() => new Set(visible.flatMap((b) => (b.kind === "quote" && b.accepted && b.recordId !== null ? [b.recordId] : []))), [visible]);
  const quoteBeat = [...visible].reverse().find((b): b is Extract<Beat, { kind: "quote" }> => b.kind === "quote" && b.accepted && b.recordId !== null && b.mentions.length > 0);
  const mention = entities.length > 1 && quoteBeat && quoteBeat.recordId !== null && quoteBeat.mentions[0] !== undefined ? { recordId: quoteBeat.recordId, entityId: quoteBeat.mentions[0] } : null;
  const verifiedRun = asNumber(verifiedLinks(entities)[0]?.data.investigation_id);
  const ghost = evidence && !ingested && lastRun !== null && !inFlight ? evidence : null;
  const docName = (id: number) => {
    const record = entities.flatMap((s) => s.entity.records).find((r) => r.id === id);
    return record ? pretty(record.source_type) : `document ${id}`;
  };
  const opened = visible.find((b) => b.kind === "opened");
  const inScope = opened?.kind === "opened" ? opened.records.length : 0;
  const compare = [...visible].reverse().find((b) => b.kind === "compare");
  const compared = compare?.kind === "compare" ? comparedSignals(compare.result) : [];
  const checks = visible.flatMap((b) => (b.kind === "check" ? [b.check] : []));
  const passed = checks.filter((c) => c.passed).length;

  let bond: Bond | null = null;
  if (entities.length === 2) {
    if (phase === "running") {
      if (!current || current.kind === "opened") bond = { label: "Investigating", tone: "active" };
      else if (current.kind === "compare") bond = { label: "Comparing identifiers", tone: "active" };
      else if (current.kind === "read" || current.kind === "tool") bond = { label: "Reading the evidence", tone: "active" };
      else if (current.kind === "quote") bond = { label: "Passage found", tone: "proposed" };
      else if (current.kind === "proposal") bond = current.decision === "same_entity" ? { label: "Proposed: same business", tone: "proposed" } : { label: "No conclusion proposed", tone: "open" };
      else if (current.kind === "check") bond = { label: `Verifying · ${current.index + 1} of ${current.total}`, tone: "proposed" };
      else if (current.kind === "verdict" || current.kind === "outcome") bond = visible.some((b) => b.kind === "verdict" && b.accepted) ? { label: "Accepted", tone: "accepted" } : { label: "No change", tone: "open" };
      else bond = { label: "Investigating", tone: "active" };
    } else if (phase === "abstained") bond = { label: "Still unresolved", tone: "open" };
    else if (phase === "declined") bond = { label: "Declined by verification", tone: "declined" };
    else bond = { label: "Identity unresolved", tone: "open" };
  }

  // ---- the words ---------------------------------------------------------------
  const street = (id: number | null | undefined) => (id == null ? null : (faces.get(id)?.street ?? null));
  let title = "";
  let text = "";
  if (phase === "loading") title = apiError ? "The API did not answer." : "Opening the case";
  else if (phase === "empty") title = "No case to investigate yet.";
  else if (phase === "fragmented") {
    title = entities.length === 2 ? "Two identities, one possible business." : entities.length === 1 ? "One identity, no open question." : `${entities.length} identities, possibly fewer businesses.`;
    text = entities.length >= 2 ? "These records may describe the same business, but the available evidence is insufficient." : "Nothing about this business is waiting for a decision.";
  } else if (phase === "running") {
    title = secondLook ? "Investigating again, with the new filing." : "Investigating both identities.";
    if (!current) text = "Starting.";
    else if (current.kind === "opened") text = `Case opened: ${current.entities.length} identities, ${current.records.length} documents in scope.`;
    else if (current.kind === "compare") text = "Comparing names, addresses, tax IDs and phone numbers.";
    else if (current.kind === "read") text = `Reading the ${docName(current.recordId).toLowerCase()} · ${read.size} of ${inScope || read.size} documents.`;
    else if (current.kind === "quote") text = current.recordId !== null ? `Quoting a passage from the ${docName(current.recordId).toLowerCase()}.` : "Quoting a passage.";
    else if (current.kind === "proposal") text = `Proposal: ${decisionWords(current.decision).toLowerCase()}. Verification decides.`;
    else if (current.kind === "check") text = `Independent check ${current.index + 1} of ${current.total}: ${checkWords(current.check.name).toLowerCase()}.`;
    else if (current.kind === "verdict") text = current.accepted ? "Verification accepted the proposal." : "Nothing is applied.";
    else if (current.kind === "tool") text = current.name === "search_records" ? "Searching the documents." : "Looking up more detail.";
    else text = "Working.";
  } else if (phase === "abstained") {
    title = "Not enough evidence, so nothing was merged.";
    const nameMatch = compared.some((s) => s.key === "name" && s.tone === "match");
    const addressDiffers = compared.some((s) => s.key === "addresses" && s.tone === "differs");
    const anyShared = compared.some((s) => s.key !== "name" && s.tone === "match");
    const seen =
      compared.length === 0
        ? "The investigation proposed no change."
        : `${nameMatch ? "The names match" : "The names are not identical"}${addressDiffers ? ", but the addresses differ" : ""}${anyShared ? "." : " and no identifier is shared."}`;
    text = `${seen} Both identities stay separate until a document connects them.`;
    if (lastRun && lastRun.proposal === null) {
      // The run ended without a proposal (a turn or time limit, or a model error): say that, not "not enough evidence".
      title = "No conclusion, so nothing was merged.";
      text = `The investigation stopped before proposing anything${lastRun.termination ? ` (${pretty(lastRun.termination).toLowerCase()})` : ""}. Both identities stay separate.`;
    }
  } else if (phase === "evidence") {
    title = "New evidence has arrived.";
    const home = street(ingested?.entityId);
    text = `A ${pretty(ingested?.record.source_type ?? "document").toLowerCase()} filing dated ${longDate(ingested?.record.document_date ?? "")} joined ${home ? `the ${home} identity` : "one identity"}. Read it, then investigate again.`;
  } else if (phase === "resolved") {
    title = "One business, verified.";
    text = `${checks.length > 0 ? `${passed} of ${checks.length} independent checks passed. ` : ""}The two identities are now one canonical profile.`;
  } else if (phase === "declined") {
    title = "The proposal was declined.";
    text = `${checks.length - passed} of ${checks.length} independent checks failed, so nothing changed.`;
  } else {
    title = "The investigation did not finish.";
    text = lastRun?.validation?.error ?? "No verdict was stored. Nothing changed.";
  }

  // ---- the panel -----------------------------------------------------------------
  const pickedEntity = pick?.kind === "entity" ? (entities.find((s) => s.entity.id === pick.id) ?? null) : null;
  const pickedRecord = pick?.kind === "record" ? pick.id : pick === null && phase === "evidence" && ingested ? ingested.record.id : null;
  const pickedGhost = pick?.kind === "ghost" && ghost !== null;
  const cites = caseRuns.flatMap((r) => (r.proposal?.evidence ?? []).filter((e) => e.accepted).map((e) => ({ runId: r.id, evidence: e })));
  const openRecord = (id: number) => setPick({ kind: "record", id });
  const pinned = pick !== null && (pickedEntity !== null || pick.kind === "record" || pickedGhost);

  let panel: ReactNode = null;
  let panelKey = phase as string;
  if (pickedGhost && ghost) {
    panelKey = "ghost";
    panel = <DocumentPanel key="ghost" pending={ghost} recordId={null} scene={entities} faces={faces} cites={[]} fresh />;
  } else if (pickedRecord !== null) {
    panelKey = `doc:${pickedRecord}`;
    panel = (
      <DocumentPanel
        key={pickedRecord}
        pending={null}
        recordId={pickedRecord}
        scene={entities}
        faces={faces}
        cites={cites.filter((c) => c.evidence.record_id === pickedRecord)}
        fresh={ingested?.record.id === pickedRecord}
        joined={ingest && ingest.record_id === pickedRecord ? ingest : null}
      />
    );
  } else if (pickedEntity) {
    panelKey = `entity:${pickedEntity.entity.id}`;
    panel = <ProfilePanel s={pickedEntity} face={faces.get(pickedEntity.entity.id) ?? null} />;
  } else if (phase === "fragmented" || phase === "evidence") {
    panel = <SignalsPanel scene={entities} />;
  } else if (phase === "resolved" && run && entities[0]) {
    panel = <ResolutionPanel run={run} beats={beats} merged={entities[0]} face={faces.get(entities[0].entity.id) ?? null} onOpen={openRecord} />;
  } else if ((phase === "running" || phase === "abstained" || phase === "declined" || phase === "failed") && run) {
    panel = <FindingsPanel run={run} beats={visible} playing={playing} paced={paced || celebrated === run.id || started === run.id} docName={docName} onOpen={openRecord} />;
  }

  // Keep the newest finding in view while a run is shown.
  const scroller = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (playing && scroller.current) scroller.current.scrollTo({ top: scroller.current.scrollHeight, behavior: "smooth" });
  }, [playing, visible.length]);

  const steps = evidence ? ["Compare records", "Investigate", "New evidence", "Verify"] : ["Compare records", "Investigate", "Verify"];
  const last = steps.length - 1;
  const stepAt =
    phase === "resolved" ? steps.length : phase === "fragmented" ? 1 : phase === "running" ? (secondLook ? last : 1) : phase === "evidence" || phase === "declined" ? last : phase === "abstained" ? (evidence && !ingested ? 2 : last) : 1;

  return (
    <div className="st">
      <aside className="st-rail">
        <a className="st-brand" href="#/story" aria-label="Resolve, guided investigation">
          Resolve
        </a>
        <nav aria-label="Sections">
          <a href="#/story" className="on" aria-current="page" title="Investigation">
            <IconInvestigate />
            <span>Investigation</span>
          </a>
          <a href="#/entities" title="Entities">
            <IconEntities />
            <span>Entities</span>
          </a>
          <a href="#/evidence" title="Evidence">
            <IconEvidence />
            <span>Evidence</span>
          </a>
          <a href="#/measured" title="Evaluation">
            <IconEvaluation />
            <span>Evaluation</span>
          </a>
        </nav>
        <a className="st-console" href="#/workspace" title="Engineering console: execution traces, tool calls, evidence spans, verification rules, model usage and cost">
          <IconConsole />
          <span>
            Engineering console
            <small>Traces, rules, costs</small>
          </span>
        </a>
      </aside>

      <div className="st-main">
        <header className="st-top">
          <h1>{demo?.business ?? faces.get(entities[0]?.entity.id ?? -1)?.name ?? "Investigation"}</h1>
          {phase !== "loading" && phase !== "empty" && (
            <ol className="st-steps" aria-label="Progress">
              {steps.map((label, i) => (
                <li key={label} className={i < stepAt ? "done" : i === stepAt ? "now" : ""} aria-current={i === stepAt ? "step" : undefined}>
                  <i>{i < stepAt && <Tick />}</i>
                  <span>{i === last && phase === "resolved" ? "Verified" : i === last && phase === "declined" ? "Declined" : label}</span>
                </li>
              ))}
            </ol>
          )}
          <div className="st-top-right">
            <span title={demo?.disclosure ?? "Every business, document and figure here was written for testing."}>Synthetic data</span>
            <Source availability={availability.data} />
          </div>
        </header>

        <div className={`st-stage ph-${phase}`}>
          <Atmosphere />
          {entities.length > 0 && (
            <StoryCanvas
              scene={entities}
              faces={faces}
              ghost={ghost}
              fresh={evidence ? { system: evidence.source_system, externalId: evidence.external_id } : null}
              reading={current?.kind === "read" ? current.recordId : null}
              read={read}
              cited={cited}
              mention={mention}
              bond={bond}
              verifiedRun={verifiedRun}
              celebrate={celebrated !== null && phase === "resolved"}
              pick={pick}
              onPick={setPick}
              inset={{ top: 150, right: 416, bottom: 150, left: 56 }}
            />
          )}

          <div className="st-lede" key={phase === "running" ? "running" : title}>
            <h2>{title}</h2>
            {text && (
              <p aria-live="polite" key={phase === "running" ? "live" : text}>
                {text}
              </p>
            )}
          </div>

          {panel && (
            <aside className="st-panel" aria-label="Details">
              {pinned && (
                <button className="st-panel-back" onClick={() => setPick(null)}>
                  <IconBack /> Back to the case
                </button>
              )}
              <div className="st-panel-scroll" ref={scroller} key={panelKey}>
                {panel}
              </div>
            </aside>
          )}

          {phase === "empty" && (
            <div className="st-note">
              <p>{demo ? "The demonstration data is not loaded." : "The queue holds no open identity question and no investigation is stored."}</p>
              <p className="st-note-sub">
                {demo ? "Load it with python -m demo.load, then reload this page." : "Load data or add a document, then come back."} <a href="#/workspace">Open the engineering console</a>
              </p>
            </div>
          )}
          {apiError && phase === "loading" && (
            <div className="st-note" role="alert">
              <p>Nothing can be shown without the API.</p>
              <p className="st-note-sub">{apiError}</p>
              <button
                className="st-quiet"
                onClick={() => {
                  scenario.reload();
                  refreshAll();
                }}
              >
                Try again
              </button>
            </div>
          )}

          {phase !== "loading" && phase !== "empty" && (
            <Dock
              phase={phase}
              run={run}
              stuck={phase === "running" ? stuck : null}
              traceId={activeId}
              ghost={ghost}
              ingested={ingested !== null}
              canInvestigate={openCase !== null}
              availability={availability.data}
              busy={busy}
              armed={armed}
              onStart={start}
              onDisarm={() => setArmed(false)}
              onAdd={addEvidence}
              onShowGhost={() => setPick({ kind: "ghost" })}
            />
          )}

          {problem && (
            <div className="st-problem" role="alert">
              <span>{problem}</span>
              <button className="st-quiet" onClick={() => setProblem(null)}>
                Dismiss
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

// -------------------------------------------------------------------- dock --
function Dock(props: {
  phase: Phase;
  run: Investigation | null;
  stuck: string | null;
  traceId: number | null;
  ghost: RecordIn | null;
  ingested: boolean;
  canInvestigate: boolean;
  availability: Availability | null;
  busy: string | null;
  armed: boolean;
  onStart: () => void;
  onDisarm: () => void;
  onAdd: () => void;
  onShowGhost: () => void;
}) {
  const { phase, availability, ghost } = props;
  const available = availability?.available === true;
  const investigate = (label: string) =>
    !props.canInvestigate ? null : (
      <>
        {props.armed && (
          <button className="st-quiet" onClick={props.onDisarm}>
            Cancel
          </button>
        )}
        <button className="st-go" disabled={!available || props.busy !== null} onClick={props.onStart}>
          {props.busy === "start" ? "Starting…" : props.armed ? `Confirm: call ${availability?.model ?? "the model"} (costs money)` : label}
        </button>
      </>
    );
  const unavailable = availability !== null && !available ? `No model is configured (${availability.reason ?? "no reason given"}). Nothing is simulated in its place.` : null;

  let heading = "";
  let body = "";
  let action: ReactNode = null;
  if (phase === "fragmented") {
    heading = "Identity investigation";
    body = unavailable ?? (props.armed ? "This calls a real model and is charged to the server's budget." : "Check whether these records describe the same business.");
    action = investigate("Investigate");
  } else if (phase === "running" && props.stuck) {
    heading = "No result yet";
    body = props.stuck;
    action = (
      <a className="st-quiet" href={props.traceId !== null ? `#/investigations/${props.traceId}` : "#/investigations"}>
        Technical trace
      </a>
    );
  } else if (phase === "running") {
    heading = "Investigation in progress";
    body = props.run?.scripted ? "Scripted stand-in. No model is called." : props.run ? `Running on ${props.run.model ?? props.run.adapter}.` : "Starting.";
  } else if (phase === "abstained" && ghost) {
    heading = "New evidence is available";
    body = `A ${pretty(ghost.source_type).toLowerCase()} filing dated ${longDate(ghost.document_date)} has not been added yet.`;
    action = (
      <>
        <button className="st-quiet" onClick={props.onShowGhost}>
          Read it first
        </button>
        <button className="st-go" disabled={props.busy !== null} onClick={props.onAdd}>
          {props.busy === "ingest" ? "Adding…" : "Add the filing"}
        </button>
      </>
    );
  } else if (phase === "abstained") {
    heading = "Still unresolved";
    body = unavailable ?? "Add a document that connects the identities, then investigate again.";
    action = (
      <>
        <a className="st-quiet" href="#/evidence">
          Add a document
        </a>
        {investigate("Investigate again")}
      </>
    );
  } else if (phase === "evidence") {
    heading = "Investigate again";
    body = unavailable ?? "Run the same investigation with the new filing in scope.";
    action = investigate("Investigate again");
  } else if (phase === "resolved") {
    heading = "Resolved";
    body = "Every step and rule behind this result is stored.";
    action = (
      <a className="st-quiet" href={props.run ? `#/investigations/${props.run.id}` : "#/workspace"}>
        See how it was decided
      </a>
    );
  } else {
    heading = phase === "declined" ? "Nothing was changed" : "No verdict";
    body = unavailable ?? (phase === "declined" ? "A proposal changes the record only when every independent check passes." : "Nothing changed. The trace shows the last stored step.");
    action = (
      <>
        <a className="st-quiet" href={props.run ? `#/investigations/${props.run.id}` : "#/workspace"}>
          Technical trace
        </a>
        {investigate("Investigate again")}
      </>
    );
  }

  return (
    <section className={`st-dock${props.armed ? " stacked" : ""}`} aria-label="Next step" key={heading}>
      <div>
        <h3>
          {heading}
          {phase === "running" && !props.stuck && <i className="st-dots" aria-hidden="true" />}
        </h3>
        <p>{body}</p>
      </div>
      {action && <div className="st-dock-actions">{action}</div>}
    </section>
  );
}

function Source({ availability }: { availability: Availability | null }) {
  if (!availability) return null;
  if (!availability.available) return <span title={availability.reason ?? ""}>No model configured</span>;
  if (availability.scripted) return <ScriptedBadge />;
  return (
    <span className="st-live" title={`adapter ${availability.adapter ?? ""}`}>
      Live model · {availability.model}
    </span>
  );
}

// ------------------------------------------------------------------ panels --
function SignalRows({ signals }: { signals: Signal[] }) {
  return (
    <ul className="pn-signals">
      {signals.map((s) => (
        <li key={s.key} title={s.note}>
          <span>{s.label}</span>
          <b className={`tn-${s.tone}`}>{s.value}</b>
        </li>
      ))}
    </ul>
  );
}

function SignalsPanel({ scene }: { scene: SceneEntity[] }) {
  const { signals, pairs } = useMemo(() => pairSignals(scene), [scene]);
  return (
    <div className="pn">
      <h3>Source signals</h3>
      {signals.length === 0 ? (
        <p className="pn-quiet">No comparison between these identities is stored.</p>
      ) : (
        <>
          <SignalRows signals={signals} />
          <p className="pn-quiet">
            From {pairs} stored document comparisons. A matching name alone is not enough to merge.
          </p>
        </>
      )}
      <a className="pn-link" href="#/workspace">
        View technical detail <IconArrow />
      </a>
    </div>
  );
}

function Passage({ quote, caption, onOpen }: { quote: string; caption: string; onOpen?: () => void }) {
  return (
    <figure className="pn-passage">
      <blockquote>{quote}</blockquote>
      <figcaption>
        {caption}
        {onOpen && (
          <button className="pn-inline" onClick={onOpen}>
            Read the document
          </button>
        )}
      </figcaption>
    </figure>
  );
}

/** The proposer's own words. Long ones are folded, never cut. */
function Said({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  const long = text.length > 260;
  return (
    <>
      <p className={`pn-said${long && !open ? " long" : ""}`}>“{text}”</p>
      {long && (
        <button className="pn-more" onClick={() => setOpen(!open)} aria-expanded={open}>
          {open ? "Show less" : "Show all"}
        </button>
      )}
    </>
  );
}

function CheckRows({ checks }: { checks: { name: string; passed: boolean; detail: string }[] }) {
  return (
    <ul className="pn-checks">
      {checks.map((c) => (
        <li key={c.name} className={c.passed ? "ok" : "no"}>
          <i>{c.passed ? <Tick /> : <Cross />}</i>
          <div>
            <b>{checkWords(c.name)}</b>
            <span>{c.detail}</span>
          </div>
        </li>
      ))}
    </ul>
  );
}

function FindingsPanel(props: { run: Investigation; beats: Beat[]; playing: boolean; paced: boolean; docName: (id: number) => string; onOpen: (id: number) => void }) {
  const { run, beats, playing } = props;
  const opened = beats.find((b) => b.kind === "opened");
  const total = opened?.kind === "opened" ? opened.records.length : 0;
  const compare = [...beats].reverse().find((b) => b.kind === "compare");
  const reads = new Set(beats.flatMap((b) => (b.kind === "read" ? [b.recordId] : [])));
  const quotes = beats.filter((b): b is Extract<Beat, { kind: "quote" }> => b.kind === "quote");
  const proposal = [...beats].reverse().find((b) => b.kind === "proposal");
  const checks = beats.flatMap((b) => (b.kind === "check" ? [b.check] : []));
  const verdict = beats.find((b) => b.kind === "verdict");
  const outcome = beats.find((b) => b.kind === "outcome");
  const errors = beats.flatMap((b) => (b.kind === "error" ? [b.message] : b.kind === "tool" && b.failed ? [`The tool ${b.name} returned an error.`] : []));
  const abstained = (outcome?.kind === "outcome" && outcome.outcome === "abstained") || checks.some((c) => c.name === "abstained");
  const state = playing || run.status === "running" ? "In progress" : run.outcome === "applied" ? "Merged" : run.outcome === "abstained" ? "No change" : run.outcome === "rejected" ? "Declined" : "No verdict";

  // While a run is shown the verdict arrives last; once it is over, it leads.
  const verdictBlock = verdict?.kind === "verdict" && (
        <section className={`pn-in pn-verdict ${verdict.accepted ? "ok" : abstained ? "hold" : "no"}`}>
          {verdict.accepted ? (
            <p>Accepted. The pipeline applies the change.</p>
          ) : abstained ? (
            <>
              <p>No change.</p>
              {proposal && <span>What would settle it: a document from a trusted source that names the other identity’s address, phone or tax ID.</span>}
            </>
          ) : (
            <p>Declined. Nothing was changed.</p>
          )}
        </section>
      );

  return (
    <div className="pn">
      <header className="pn-head">
        <h3>Findings</h3>
        <span className={`pn-state${playing ? " live" : ""}`}>{state}</span>
      </header>

      {!playing && verdictBlock}

      {compare?.kind === "compare" && (
        <section className="pn-in">
          <h4>What matches, differs or is missing</h4>
          <SignalRows signals={comparedSignals(compare.result)} />
        </section>
      )}

      {reads.size > 0 && (
        <section className="pn-in">
          <h4>Evidence read</h4>
          <div className="pn-meter" role="img" aria-label={`${reads.size} of ${total} documents read`}>
            <i style={{ width: `${total > 0 ? Math.min(100, (reads.size / total) * 100) : 100}%` }} />
          </div>
          <p className="pn-count">
            {reads.size} of {total || reads.size} documents
          </p>
        </section>
      )}

      {quotes.map((q) => (
        <section className="pn-in" key={q.seq}>
          <h4>{!q.accepted ? "Passage not accepted" : q.mentions.length > 0 ? "Connecting passage" : "Quoted passage"}</h4>
          <Passage
            quote={q.quote}
            caption={`${q.recordId !== null ? `From the ${props.docName(q.recordId).toLowerCase()}.` : ""}${q.accepted ? (q.mentions.length > 0 ? " It names the other identity." : "") : " The words were not found as quoted."}`}
            onOpen={q.recordId !== null && !playing ? () => props.onOpen(q.recordId ?? 0) : undefined}
          />
        </section>
      ))}

      {errors.length > 0 && (
        <section className="pn-in">
          <h4>Problems</h4>
          {errors.map((e, i) => (
            <p className="pn-bad" key={i}>
              {e}
            </p>
          ))}
        </section>
      )}

      {proposal?.kind === "proposal" && (
        <section className="pn-in pn-proposal">
          <h4>
            Proposal
            <span className="pn-by">
              from <RunSource run={run} />
            </span>
          </h4>
          <p className="pn-decision">{decisionWords(proposal.decision)}</p>
          {proposal.rationale && <Said text={proposal.rationale} />}
        </section>
      )}

      {checks.length > 0 && (
        <section className="pn-in pn-verify">
          <h4>
            Independent verification
            <span className="pn-by">no model</span>
          </h4>
          <CheckRows checks={checks} />
        </section>
      )}

      {playing && verdictBlock}

      {!playing && run.status !== "running" && (
        <footer className="pn-foot">
          <p>
            Investigation #{run.id} took {formatDuration(run.latency_ms)} on the server{props.paced ? "; its stored steps were shown here at reading speed" : ""}.
          </p>
          <a className="pn-link" href={`#/investigations/${run.id}`}>
            View technical trace <IconArrow />
          </a>
        </footer>
      )}
    </div>
  );
}

function DocumentPanel(props: {
  recordId: number | null;
  pending: RecordIn | null;
  scene: SceneEntity[];
  faces: Map<number, Face>;
  cites: { runId: number; evidence: ProposalEvidence }[];
  fresh?: boolean;
  joined?: IngestResult | null;
}) {
  const { recordId, pending, scene } = props;
  const loaded = useLoad<RecordOut | null>(() => (recordId === null ? Promise.resolve(null) : api.record(recordId)), [recordId]);
  const record = pending ?? loaded.data;
  if (!record) return <div className="pn">{loaded.error ? <p className="pn-bad">Could not load the document: {loaded.error}</p> : <p className="pn-quiet">Opening the document…</p>}</div>;

  const text = record.raw_text;
  const entityId = loaded.data?.entity_id ?? null;
  const claims = recordId === null ? [] : scene.flatMap((s) => s.facts.flatMap((f) => [...f.supporting, ...f.conflicting].filter((c) => c.record_id === recordId).map((c) => ({ ...c, attribute: f.attribute, period: f.period }))));
  const seen = new Set<number>();
  const ownClaims = claims.filter((c) => (seen.has(c.claim_id) ? false : (seen.add(c.claim_id), true)));
  const mentions = crossMentions(text, pending ? null : entityId, scene);
  // A stored citation is marked only where the document really reads as quoted.
  const cited = props.cites.filter((c) => text.slice(c.evidence.span_start, c.evidence.span_start + c.evidence.quote.length) === c.evidence.quote);
  const spans: Span[] = [
    ...ownClaims.map((c): Span => ({ start: c.span_start, end: c.span_end, kind: "claim" })),
    ...mentions.map((m): Span => ({ start: m.start, end: m.end, kind: "mention" })),
    ...cited.map((c): Span => ({ start: c.evidence.span_start, end: c.evidence.span_start + c.evidence.quote.length, kind: "cited" })),
  ];
  const home = entityId !== null ? props.faces.get(entityId) : undefined;

  return (
    <div className="pn pn-doc">
      <header className="pn-doc-head">
        <SourceGlyph type={record.source_type} />
        <div>
          <h3>{pretty(record.source_type)}</h3>
          <p>
            {longDate(record.document_date)}
            {home && scene.length > 1 && home.street ? ` · held by ${home.street}` : ""}
          </p>
        </div>
        {pending ? <em className="pn-tag">Not added yet</em> : props.fresh ? <em className="pn-tag">New evidence</em> : null}
      </header>

      <div className="pn-sheet">
        {cut(text, spans).map((piece, i) => (piece.kind ? <mark key={i} className={`mk-${piece.kind}`}>{piece.text}</mark> : <span key={i}>{piece.text}</span>))}
      </div>

      <ul className="pn-legend">
        {cited.map((c) => (
          <li key={c.evidence.id} className="lg-cited">
            <i /> Quoted as evidence by investigation #{c.runId}.
          </li>
        ))}
        {cited.length === 0 &&
          mentions.map((m) => (
            <li key={`${m.entityId}:${m.start}`} className="lg-mention">
              <i /> The same words as the address on the {pretty(m.fromType).toLowerCase()} of the {props.faces.get(m.entityId)?.street ?? "other"} identity. A text match only, not yet verified.
            </li>
          ))}
        {ownClaims.length > 0 && (
          <li className="lg-claim">
            <i /> Values read from this document: {ownClaims.map((c) => pretty(c.attribute).toLowerCase()).join(", ")}.
          </li>
        )}
      </ul>

      {props.joined && (
        <p className="pn-quiet">
          Stored as document {props.joined.record_id}, compared with {props.joined.candidates_compared} candidates, {props.joined.entity_created ? "and started a new identity" : "and joined an existing identity"}.
        </p>
      )}
      <p className="pn-quiet">Synthetic document, shown as stored.</p>
    </div>
  );
}

const REASON: Record<string, string> = {
  UNRESOLVED: "sources disagree, so no value is published",
  INSUFFICIENT_EVIDENCE: "too little independent support, so no value is published",
};

function ProfilePanel({ s, face }: { s: SceneEntity; face: Face | null }) {
  return (
    <div className="pn">
      <h3>{face?.name ?? s.entity.canonical_name ?? `Entity ${s.entity.id}`}</h3>
      <p className="pn-quiet">
        {s.entity.records.length} documents · {yearsOf(s.entity.records.map((r) => r.document_date))}
      </p>
      <dl className="pn-facts">
        {s.facts.map((fact) => {
          const quote = fact.supporting[0]?.quote;
          return (
            <div key={fact.id}>
              <dt>{pretty(`${fact.attribute}${fact.period ? ` ${fact.period}` : ""}`)}</dt>
              {fact.status === "RESOLVED" ? <dd>{quote ?? fact.resolved_value}</dd> : <dd className="none">{REASON[fact.status] ?? fact.status.toLowerCase()}</dd>}
            </div>
          );
        })}
      </dl>
      <a className="pn-link" href={`#/entities/${s.entity.id}`}>
        Open the full profile <IconArrow />
      </a>
    </div>
  );
}

function ResolutionPanel(props: { run: Investigation; beats: Beat[]; merged: SceneEntity; face: Face | null; onOpen: (id: number) => void }) {
  const { run, merged, face } = props;
  const former = useMemo(() => formerIdentities(props.beats, merged), [props.beats, merged]);
  const address = merged.facts.find((f) => f.attribute === "address") ?? null;
  const earlier = address?.status === "RESOLVED" && address.contradiction_type === "TEMPORAL_UPDATE" ? address.conflicting : [];
  const earlierQuote = [...earlier].sort((a, b) => b.quote.length - a.quote.length)[0]?.quote ?? null;
  const checks = run.validation?.checks ?? [];
  const passed = checks.filter((c) => c.passed).length;
  const quotes = (run.proposal?.evidence ?? []).filter((e) => e.accepted);
  // A passage "connects" when the run's stored tool result found the other identity's identifier in it.
  const naming = new Set(props.beats.flatMap((b) => (b.kind === "quote" && b.accepted && b.mentions.length > 0 ? [`${b.recordId}:${b.quote}`] : [])));
  const connecting = quotes.filter((q) => naming.has(`${q.record_id}:${q.quote}`));
  const lead = connecting.length > 0 ? connecting : quotes;
  const rest = quotes.filter((q) => !lead.includes(q));
  const source = (id: number) => {
    const record = merged.entity.records.find((r) => r.id === id);
    return record ? `${pretty(record.source_type)}, ${longDate(record.document_date)}.` : `Document ${id}.`;
  };
  const opened = props.beats.find((b) => b.kind === "opened");
  const counted = opened?.kind === "opened" && former.reduce((n, f) => n + f.recordIds.length, 0) === opened.records.length;
  const published = merged.facts.filter((f) => f.status === "RESOLVED").length;

  return (
    <div className="pn pn-resolution">
      <h3>Before and after</h3>

      <section className="pn-before">
        <h4>Before · {former.length} identities</h4>
        {former.map((f) => (
          <p key={f.entityId}>
            <b>{f.address ?? `Entity ${f.entityId}`}</b>
            <span>
              {counted ? `${f.recordIds.length} documents · ` : ""}
              {f.years}
            </span>
          </p>
        ))}
      </section>

      <section className="pn-after">
        <h4>After · one canonical profile</h4>
        <p className="pn-name">{face?.name ?? merged.entity.canonical_name}</p>
        <dl>
          {face?.address && (
            <div>
              <dt>Current address</dt>
              <dd>{face.address}</dd>
            </div>
          )}
          {earlierQuote && (
            <div>
              <dt>Earlier address</dt>
              <dd>
                {earlierQuote} <span>({yearsOf(earlier.map((e) => e.document_date))} documents)</span>
              </dd>
            </div>
          )}
          <div>
            <dt>Evidence</dt>
            <dd>
              {merged.entity.records.length} documents, {published} of {merged.facts.length} facts published
            </dd>
          </div>
        </dl>
      </section>

      {quotes.length > 0 && (
        <section>
          <h4>{connecting.length > 0 ? (connecting.length === 1 ? "The passage that connected them" : "The passages that connected them") : "Supporting evidence"}</h4>
          {lead.map((q) => (
            <Passage key={q.id} quote={q.quote} caption={source(q.record_id)} onOpen={() => props.onOpen(q.record_id)} />
          ))}
          {rest.length > 0 && (
            <details className="pn-details">
              <summary>
                {rest.length} more quoted {rest.length === 1 ? "passage" : "passages"}
              </summary>
              {rest.map((q) => (
                <Passage key={q.id} quote={q.quote} caption={source(q.record_id)} onOpen={() => props.onOpen(q.record_id)} />
              ))}
            </details>
          )}
        </section>
      )}

      <section>
        <h4>How it was decided</h4>
        <p className="pn-how">
          <span>
            Proposed by <RunSource run={run} />
          </span>
          <span>
            Accepted by verification: {passed} of {checks.length} independent checks passed
          </span>
        </p>
        <details className="pn-details">
          <summary>Show the checks</summary>
          <CheckRows checks={checks} />
        </details>
      </section>

      <footer className="pn-foot">
        <a className="pn-link" href={`#/investigations/${run.id}`}>
          View technical trace <IconArrow />
        </a>
        <a className="pn-link" href={`#/entities/${merged.entity.id}`}>
          Open the canonical profile <IconArrow />
        </a>
      </footer>
    </div>
  );
}

// -------------------------------------------------------------- atmosphere --
/** Slow contour lines behind the canvas. Decoration only: it carries no data. */
function Atmosphere() {
  const paths = useMemo(() => {
    const out: string[] = [];
    for (let i = 0; i < 15; i++) {
      const base = 40 + i * 54;
      let d = "";
      for (let x = 0; x <= 1200; x += 40) {
        const y = base + Math.sin(x / 190 + i * 0.62) * 34 + Math.sin(x / 83 + i * 1.7) * 9 + (x / 1200) * (i % 2 === 0 ? 46 : -30);
        d += `${x === 0 ? "M" : "L"}${x},${y.toFixed(1)}`;
      }
      out.push(d);
    }
    return out;
  }, []);
  return (
    <svg className="st-atmosphere" viewBox="0 0 1200 800" preserveAspectRatio="none" aria-hidden="true">
      {paths.map((d, i) => (
        <path key={i} d={d} vectorEffect="non-scaling-stroke" />
      ))}
    </svg>
  );
}

// ------------------------------------------------------------------- icons --
const stroke = { fill: "none", stroke: "currentColor", strokeWidth: 1.4, strokeLinecap: "round" as const, strokeLinejoin: "round" as const };
const Tick = () => (
  <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
    <path d="M2 5.200 4.200 7.400 8 3" {...stroke} strokeWidth={1.6} />
  </svg>
);
const Cross = () => (
  <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
    <path d="M2.500 2.500l5 5M7.500 2.500l-5 5" {...stroke} strokeWidth={1.6} />
  </svg>
);
const IconArrow = () => (
  <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
    <path d="M4.500 2.500 8 6l-3.500 3.500" {...stroke} />
  </svg>
);
const IconBack = () => (
  <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
    <path d="M7.500 2.500 4 6l3.500 3.500" {...stroke} />
  </svg>
);
const IconInvestigate = () => (
  <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
    <circle cx="9" cy="4" r="2" {...stroke} />
    <circle cx="4" cy="14" r="2" {...stroke} />
    <circle cx="14" cy="14" r="2" {...stroke} />
    <path d="M8 5.800 5 12.200M10 5.800l3 6.400" {...stroke} />
  </svg>
);
const IconEntities = () => (
  <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
    <path d="m9 2.500 6.500 3.300L9 9.100 2.500 5.800zM2.500 9.200 9 12.500l6.500-3.300M2.500 12.400 9 15.700l6.500-3.300" {...stroke} />
  </svg>
);
const IconEvidence = () => (
  <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
    <rect x="3.500" y="2.500" width="11" height="13" rx="2" {...stroke} />
    <path d="M6.500 9h5" {...stroke} />
  </svg>
);
const IconEvaluation = () => (
  <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
    <rect x="2.500" y="2.500" width="13" height="13" rx="2.500" {...stroke} />
    <path d="m6 9.300 2.200 2.200L12.200 7" {...stroke} />
  </svg>
);
const IconConsole = () => (
  <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
    <rect x="2" y="3" width="14" height="12" rx="2" {...stroke} />
    <path d="m5.500 7.500 2.300 1.800-2.300 1.800M9.800 11.300h2.800" {...stroke} />
  </svg>
);
