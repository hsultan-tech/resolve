// Proposal -> verifier -> canonical state.
//
// The investigation only proposes. The deterministic verifier runs its checks
// and decides. This panel shows the three stages side by side, exactly as the
// API stored them: `proposal`, `validation.checks`, `validation.applied`.
import { ReactNode } from "react";
import { Check, Investigation, ProposalEvidence } from "../api";
import { asNumber, asRecord, asString, pretty, RunSource } from "./ui";

/** Readable names for the verifier's checks. An unknown check keeps its stored name. */
const CHECK_LABELS: Record<string, string> = {
  evidence: "Evidence existence",
  cannot_link: "Identity constraints",
  names_compatible: "Name compatibility",
  cross_reference: "Cross-reference",
  evidence_authority: "Source authority",
  abstained: "Abstention",
};

export const checkLabel = (name: string) => CHECK_LABELS[name] ?? pretty(name);

export function CheckList({ checks }: { checks: Check[] }) {
  return (
    <div className="checks">
      {checks.map((check) => (
        <div key={check.name} className={`check ${check.passed ? "pass" : "fail"}`}>
          <span className="check-mark" aria-label={check.passed ? "passed" : "failed"}>
            {check.passed ? <Tick /> : <Cross />}
          </span>
          <div>
            <div className="check-name">
              {checkLabel(check.name)} <code>{check.name}</code>
            </div>
            <div className="check-detail">{check.detail}</div>
          </div>
        </div>
      ))}
    </div>
  );
}

const Tick = () => (
  <svg width="9" height="9" viewBox="0 0 10 10" aria-hidden="true">
    <path d="M2 5.2 4.2 7.4 8 3" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);
const Cross = () => (
  <svg width="8" height="8" viewBox="0 0 10 10" aria-hidden="true">
    <path d="M2.5 2.5 7.5 7.5M7.5 2.5 2.5 7.5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
  </svg>
);

interface Props {
  run: Investigation | null;
  /** Open a cited quote in its source document. */
  onOpenEvidence?: (evidence: ProposalEvidence) => void;
}

export function VerificationPanel({ run, onOpenEvidence }: Props) {
  if (!run) {
    return (
      <div className="vp vp-empty">
        <Stage n="Proposes" title="Investigation" tone="idle">
          <p className="vp-idle">No run selected. An investigation reads the documents and files a proposal with exact quotes.</p>
        </Stage>
        <Arrow />
        <Stage n="Decides" title="Deterministic verifier" tone="idle">
          <p className="vp-idle">Independent checks run on every proposal. No model is involved in this stage.</p>
        </Stage>
        <Arrow />
        <Stage n="Changes" title="Canonical record" tone="idle">
          <p className="vp-idle">Only an accepted proposal is applied. Otherwise nothing changes.</p>
        </Stage>
      </div>
    );
  }

  const running = run.status === "running";
  const proposal = run.proposal;
  const validation = run.validation;
  const checks = validation?.checks ?? [];
  const failed = checks.filter((c) => !c.passed).length;
  const abstained = run.outcome === "abstained";
  const applied = asRecord(validation?.applied);
  const verifierTone = running || !validation ? "idle" : validation.accepted ? "good" : abstained ? "muted" : "bad";
  const stateTone = run.outcome === "applied" ? "good" : running ? "idle" : "muted";

  return (
    <div className="vp">
      <Stage n="Proposes" title={`Investigation #${run.id}`} tone={proposal ? "accent" : "idle"}>
        {!proposal && <p className="vp-idle">{running ? "Running. No proposal filed yet." : "The run ended without a proposal."}</p>}
        {proposal && (
          <>
            <div className="vp-decision">
              <code>{proposal.decision}</code>
              {proposal.value != null && <span className="mono"> {proposal.value}</span>}
              <span className="vp-by">
                by <RunSource run={run} />
              </span>
            </div>
            <p className="vp-text">{proposal.rationale}</p>
            {(proposal.evidence ?? []).map((e) => (
              <button key={e.id} className="vp-quote" onClick={() => onOpenEvidence?.(e)} title="Open this quote in its source document">
                <span className="vp-quote-id">
                  {e.id} · record {e.record_id}
                  {!e.accepted && " · not accepted"}
                </span>
                <span className="vp-quote-text">{e.quote}</span>
              </button>
            ))}
            {(proposal.evidence ?? []).length === 0 && <p className="vp-idle">No quote was cited.</p>}
          </>
        )}
      </Stage>
      <Arrow />
      <Stage
        n="Decides"
        title="Deterministic verifier"
        tone={verifierTone}
      >
        {validation && checks.length > 0 && (
          <div className={`vp-verdict v-${verifierTone}`}>
            {validation.accepted ? "Accepted" : abstained ? "Nothing to verify" : "Declined"}
            <span>
              {checks.length - failed} of {checks.length} checks passed
            </span>
          </div>
        )}
        {validation?.error && <p className="error-note">Run failed before a verdict: {validation.error}</p>}
        {!validation && <p className="vp-idle">{running ? "Waiting for a proposal." : "No verdict was stored."}</p>}
        {validation?.note && <p className="vp-idle">{validation.note}</p>}
        {checks.length > 0 && <CheckList checks={checks} />}
      </Stage>
      <Arrow />
      <Stage n="Changes" title="Canonical record" tone={stateTone}>
        {running && <p className="vp-idle">Unchanged while the run is in progress.</p>}
        {!running && applied && (
          <>
            <div className="vp-decision good">
              <code>{asString(applied.action) ?? "applied"}</code>
            </div>
            <AppliedChange applied={applied} />
            {validation?.basis && (
              <p className="vp-idle">
                basis <code>{validation.basis}</code>
              </p>
            )}
          </>
        )}
        {!running && !applied && (
          <>
            <div className="vp-decision">
              <code>unchanged</code>
            </div>
            <p className="vp-text">
              {run.outcome === "abstained"
                ? "The proposal was an abstention. Entities and facts are exactly as before."
                : run.outcome === "rejected"
                  ? "The verifier declined the proposal. Nothing was written."
                  : run.outcome === "failed"
                    ? "The run failed. Nothing was written."
                    : "Nothing was written."}
            </p>
          </>
        )}
      </Stage>
    </div>
  );
}

/** What the pipeline wrote, read from `validation.applied`. */
function AppliedChange({ applied }: { applied: Record<string, unknown> }) {
  const kept = asNumber(applied.kept_entity_id);
  const absorbed = asNumber(applied.absorbed_entity_id);
  if (kept !== null && absorbed !== null) {
    return (
      <p className="vp-text">
        Entity {absorbed} was merged into <a href={`#/entities/${kept}`}>entity {kept}</a> by the pipeline.
      </p>
    );
  }
  return (
    <dl className="kv">
      {Object.entries(applied)
        .filter(([key]) => key !== "action")
        .map(([key, value]) => (
          <div key={key} style={{ display: "contents" }}>
            <dt>{key.replace(/_/g, " ")}</dt>
            <dd>{typeof value === "object" ? JSON.stringify(value) : String(value)}</dd>
          </div>
        ))}
    </dl>
  );
}

function Stage(props: { n: string; title: string; tone: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section className={`vp-stage tone-${props.tone}`}>
      <header>
        <span className="vp-role">{props.n}</span>
        <span className="vp-title">{props.title}</span>
        {props.aside && <span className="vp-aside">{props.aside}</span>}
      </header>
      <div className="vp-body">{props.children}</div>
    </section>
  );
}

const Arrow = () => (
  <svg className="vp-arrow" width="18" height="12" viewBox="0 0 18 12" aria-hidden="true">
    <path d="M0 6h15M11 2l4 4-4 4" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);
