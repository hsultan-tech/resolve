// One investigation: who ran it, what it cost, and its full stored trace.
import { Investigation, ProposalEvidence } from "../api";
import { useTrace } from "../hooks";
import { EntityNames } from "../names";
import { CaseQuestion } from "./InvestigationsPage";
import { Timeline } from "./Timeline";
import { VerificationPanel } from "./Verification";
import { Badge, ErrorNote, formatDuration, formatInt, formatTime, Loading, Metric, OutcomeBadge, Section } from "./ui";

export function InvestigationDetail({ id, names }: { id: number; names: EntityNames }) {
  const { investigation, events, error, polling, stalled } = useTrace(id);

  if (error) return <ErrorNote message={error} />;
  if (!investigation) return <Loading />;
  const run = investigation;

  return (
    <>
      <p className="crumbs">
        <a href="#/investigations">Investigations</a> / #{run.id}
      </p>
      <h1>
        Investigation #{run.id} <OutcomeBadge outcome={run.outcome} status={run.status} />
      </h1>
      <p className="lede">
        <CaseQuestion subject={run.subject} names={names} />
      </p>

      {run.scripted ? (
        <div className="scripted-banner" role="note">
          <strong>SCRIPTED — not AI.</strong> This run was produced by the scripted test adapter{" "}
          <code>{run.adapter}</code>. No language model was called. It shows how the harness and the verifier behave;
          it says nothing about how well a model investigates.
        </div>
      ) : (
        <div className="model-banner" role="note">
          Model run: adapter <code>{run.adapter}</code>, model <code>{run.model ?? "unknown"}</code>.
        </div>
      )}

      <RunMetrics run={run} />

      {stalled && (
        <p className="notice notice-warn">
          <strong>This run never completed.</strong> It has been marked "running" for longer than a run is allowed
          to take, so it was probably interrupted (for example by an API restart). Polling has stopped; the events
          below are everything that was stored.
        </p>
      )}

      {run.validation?.error && (
        <p className="error-note">The run failed before a verdict: {run.validation.error}</p>
      )}

      <Section title="Proposal, verifier, canonical record">
        <div className="vp-frame">
          <VerificationPanel run={run} />
        </div>
      </Section>

      <Section
        title="Execution trace"
        aside={
          <span className="quiet">
            {events.length} stored event(s){polling ? " · polling every second" : ""}
          </span>
        }
      >
        <Timeline events={events} live={polling} run={run} />
      </Section>

      {run.proposal?.evidence && run.proposal.evidence.length > 0 && (
        <Section title="Evidence cited in the proposal" aside={<span className="quiet">exact quotes from source records</span>}>
          <CitedEvidence evidence={run.proposal.evidence} />
        </Section>
      )}
    </>
  );
}

function RunMetrics({ run }: { run: Investigation }) {
  return (
    <dl className="metrics">
      <Metric label="Adapter">{run.adapter}</Metric>
      <Metric label="Model">{run.model ?? (run.scripted ? "none (scripted)" : "—")}</Metric>
      <Metric label="Stopped because">{run.termination ?? (run.status === "running" ? "still running" : "—")}</Metric>
      <Metric label="Model turns">{run.steps}</Metric>
      <Metric label="Tool calls">{run.tool_calls}</Metric>
      <Metric label="Tokens in / out">
        {formatInt(run.input_tokens)} / {formatInt(run.output_tokens)}
      </Metric>
      {(run.cache_read_tokens ?? 0) + (run.cache_write_tokens ?? 0) > 0 && (
        <Metric label="Cache read / write">
          {formatInt(run.cache_read_tokens ?? 0)} / {formatInt(run.cache_write_tokens ?? 0)}
        </Metric>
      )}
      <Metric label="Cost (estimate)">
        {run.cost_usd === null ? (run.scripted ? "none (scripted)" : "not available") : `$${run.cost_usd.toFixed(4)}`}
      </Metric>
      <Metric label="Latency">{formatDuration(run.latency_ms)}</Metric>
      <Metric label="Started">{formatTime(run.started_at)}</Metric>
    </dl>
  );
}

function CitedEvidence({ evidence }: { evidence: ProposalEvidence[] }) {
  return (
    <div className="cited">
      <table className="grid">
        <thead>
          <tr>
            <th>Id</th>
            <th>Record</th>
            <th>Quote (untrusted document text)</th>
            <th>Tool check</th>
          </tr>
        </thead>
        <tbody>
          {evidence.map((item) => (
            <tr key={item.id}>
              <td>
                <code>{item.id}</code>
              </td>
              <td>record {item.record_id}</td>
              <td>
                <span className="quote">{item.quote}</span>
              </td>
              <td>
                {item.accepted ? <Badge tone="good">quote found</Badge> : <Badge tone="warn">{item.reason || "not accepted"}</Badge>}
                {item.injection_signals.length > 0 && (
                  <Badge tone="warn">guard: {item.injection_signals.join(", ")}</Badge>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
