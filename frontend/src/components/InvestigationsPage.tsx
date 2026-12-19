// Investigations: what is waiting, and what has been run.
import { useState } from "react";
import { api, ApiError, Availability, Case, Investigation, Queue } from "../api";
import { useLoad } from "../hooks";
import { EntityNames, entityLabel } from "../names";
import { ErrorNote, formatDuration, formatInt, formatTime, Loading, OutcomeBadge, ScriptedBadge, Section } from "./ui";

export function InvestigationsPage({ names }: { names: EntityNames }) {
  const availability = useLoad(api.availability, []);
  const queue = useLoad(() => api.queue(50), []);
  const runs = useLoad(() => api.investigations(200), []);

  return (
    <>
      <h1>Investigations</h1>
      <p className="lede">
        The deterministic rules decide most questions. The ones they cannot decide — two entities that might be the
        same business, or sources that disagree about a value — are queued here. An investigation may only{" "}
        <em>propose</em> a change; a deterministic verifier accepts or rejects it.
      </p>

      <AvailabilityNote state={availability.data} error={availability.error} />

      <Section title="Open queue" aside={<button onClick={queue.reload}>Refresh</button>}>
        {queue.error && <ErrorNote message={queue.error} />}
        {queue.loading && !queue.data && <Loading />}
        {queue.data && (
          <QueueView
            queue={queue.data}
            names={names}
            canStart={availability.data?.available === true}
            onStarted={(id) => {
              window.location.hash = `#/investigations/${id}`;
            }}
          />
        )}
      </Section>

      <Section title="Runs" aside={<button onClick={runs.reload}>Refresh</button>}>
        {runs.error && <ErrorNote message={runs.error} />}
        {runs.loading && !runs.data && <Loading />}
        {runs.data && <RunsTable runs={runs.data} names={names} />}
      </Section>
    </>
  );
}

function AvailabilityNote({ state, error }: { state: Availability | null; error: string | null }) {
  if (error) return <ErrorNote message={error} />;
  if (!state) return null;
  if (!state.available) {
    return (
      <p className="notice notice-warn">
        <strong>No model is configured, so new investigations cannot be started.</strong> The API reports:{" "}
        {state.reason ?? "no reason given"}. Nothing is simulated in its place; stored runs below can still be read.
      </p>
    );
  }
  return (
    <p className="notice">
      Investigations will run on adapter <code>{state.adapter}</code>
      {state.model ? (
        <>
          , model <code>{state.model}</code>
        </>
      ) : null}
      . {state.scripted ? <ScriptedBadge /> : "Starting one calls the model and costs money."}
    </p>
  );
}

// ------------------------------------------------------------------- queue --
const FUNNEL_LABELS: Record<string, string> = {
  undecided_pairs: "undecided entity pairs",
  unresolved_conflicts: "unresolved source conflicts",
  skipped_two_tax_ids: "skipped: two different tax IDs (can never merge)",
  skipped_already_ruled: "skipped: already ruled by a verified link",
  skipped_already_investigated: "skipped: already investigated, nothing changed since",
  selected: "selected for investigation",
  over_limit: "over the page limit",
};

function QueueView(props: { queue: Queue; names: EntityNames; canStart: boolean; onStarted: (id: number) => void }) {
  const { queue, names, canStart, onStarted } = props;
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function start(c: Case, key: string) {
    setBusy(key);
    setError(null);
    try {
      onStarted((await api.startInvestigation(c)).id);
    } catch (failure) {
      const unavailable = failure instanceof ApiError && failure.status === 503;
      setError(
        unavailable
          ? "The API answered 503 investigation_unavailable: no model credentials are configured."
          : failure instanceof Error
            ? failure.message
            : String(failure),
      );
    } finally {
      setBusy(null);
    }
  }

  return (
    <>
      <div className="funnels">
        {Object.entries(queue.funnel).map(([kind, counts]) => (
          <table key={kind} className="funnel">
            <caption>{kind} cases</caption>
            <tbody>
              {Object.entries(counts).map(([name, count]) => (
                <tr key={name} className={name === "selected" ? "funnel-selected" : ""}>
                  <td className="num">{formatInt(count)}</td>
                  <td>{FUNNEL_LABELS[name] ?? name}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ))}
      </div>
      {error && <p className="error-note">{error}</p>}
      {queue.cases.length === 0 ? (
        <p className="quiet">No case is waiting. Every undecided question has been ruled or already investigated.</p>
      ) : (
        <table className="grid">
          <thead>
            <tr>
              <th>Kind</th>
              <th>Question</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {queue.cases.map((c) => {
              const key = `${c.kind}:${c.entity_a}:${c.entity_b}:${c.reconciliation_id}`;
              return (
                <tr key={key}>
                  <td>{c.kind}</td>
                  <td>
                    <CaseQuestion subject={c} names={names} />
                  </td>
                  <td className="actions">
                    <button
                      disabled={!canStart || busy !== null}
                      title={canStart ? "Start an investigation of this case" : "No model is configured"}
                      onClick={() => start(c, key)}
                    >
                      {busy === key ? "Starting…" : "Investigate"}
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </>
  );
}

/** The question a case asks, with links to the entities involved. */
export function CaseQuestion({ subject, names }: { subject: Case; names: EntityNames }) {
  const link = (id: number) => <a href={`#/entities/${id}`}>{entityLabel(names, id)}</a>;
  if (subject.kind === "identity" && subject.entity_b !== null) {
    return (
      <>
        Are {link(subject.entity_a)} and {link(subject.entity_b)} the same business?
      </>
    );
  }
  return (
    <>
      Which value is right for reconciliation #{subject.reconciliation_id} of {link(subject.entity_a)}?
    </>
  );
}

// -------------------------------------------------------------------- runs --
function RunsTable({ runs, names }: { runs: Investigation[]; names: EntityNames }) {
  if (runs.length === 0) return <p className="quiet">No investigation has been run against this database.</p>;
  const scripted = runs.filter((r) => r.scripted).length;
  return (
    <>
      <p className="quiet">
        {runs.length} run(s) shown, newest first: {scripted} scripted (not AI), {runs.length - scripted} with a model.
      </p>
      <table className="grid">
        <thead>
          <tr>
            <th>#</th>
            <th>Question</th>
            <th>Adapter</th>
            <th>Outcome</th>
            <th>Stopped because</th>
            <th className="num">Turns</th>
            <th className="num">Tools</th>
            <th className="num">Tokens</th>
            <th className="num">Cost</th>
            <th className="num">Time</th>
            <th>Started</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => (
            <tr key={run.id}>
              <td>
                <a href={`#/investigations/${run.id}`}>#{run.id}</a>
              </td>
              <td>
                <CaseQuestion subject={run.subject} names={names} />
              </td>
              <td>
                {run.scripted ? <ScriptedBadge /> : <code>{run.model ?? run.adapter}</code>}
                {run.scripted && <div className="quiet">{run.adapter}</div>}
              </td>
              <td>
                <OutcomeBadge outcome={run.outcome} status={run.status} />
              </td>
              <td>
                <code>{run.termination ?? "—"}</code>
              </td>
              <td className="num">{run.steps}</td>
              <td className="num">{run.tool_calls}</td>
              <td className="num">{formatInt(run.input_tokens + run.output_tokens)}</td>
              <td className="num">{run.cost_usd === null ? "—" : `$${run.cost_usd.toFixed(4)}`}</td>
              <td className="num">{formatDuration(run.latency_ms)}</td>
              <td>{formatTime(run.started_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
