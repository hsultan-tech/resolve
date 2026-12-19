// A guide for the recorded demonstration: three acts, each with the links and
// buttons it needs.
//
// The guide stores no outcome. The documents come from GET /demo/scenario
// (inputs only); everything it says about the current state — how many
// entities, which questions are open, how each run ended — is read from the
// same API calls the other screens use.
import { useState } from "react";
import { api, Case, EntityOut, Investigation, Reconciliation } from "../api";
import { useLoad } from "../hooks";
import { EntityNames } from "../names";
import { AddEvidenceForm } from "./AddEvidence";
import { describeStartFailure } from "./start";
import { ErrorNote, Loading, OutcomeBadge, ScriptedBadge, Section, VerdictBadge } from "./ui";

interface StoryEntity {
  entity: EntityOut;
  facts: Reconciliation[];
}

export function DemoGuide({ names }: { names: EntityNames }) {
  const [version, setVersion] = useState(0);
  const refresh = () => setVersion((v) => v + 1);
  const scenario = useLoad(api.demoScenario, []);
  const availability = useLoad(api.availability, []);
  const search = scenario.data?.search;
  const story = useLoad(async (): Promise<StoryEntity[]> => {
    if (!search) return [];
    const found = await api.entities(search, 20);
    return Promise.all(
      found.map(async (e) => ({ entity: await api.entity(e.id), facts: await api.entityReconciliations(e.id) })),
    );
  }, [search, version]);
  const counterSearch = scenario.data?.counterexample.search;
  const counter = useLoad(async (): Promise<StoryEntity[]> => {
    if (!counterSearch) return [];
    const found = await api.entities(counterSearch, 20);
    return Promise.all(
      found.map(async (e) => ({ entity: await api.entity(e.id), facts: await api.entityReconciliations(e.id) })),
    );
  }, [counterSearch, version]);
  const queue = useLoad(() => api.queue(50), [version]);
  const runs = useLoad(() => api.investigations(200), [version]);

  if (scenario.error) {
    return (
      <>
        <h1>Demonstration</h1>
        <p className="notice notice-warn">
          <strong>This API is not the demo server.</strong> The guide needs <code>GET /demo/scenario</code>, which only{" "}
          <code>python -m demo.serve</code> provides ({scenario.error}). Load the scenario with{" "}
          <code>python -m demo.load</code>, then start <code>python -m demo.serve</code>.
        </p>
      </>
    );
  }
  if (!scenario.data) return <Loading />;
  const demo = scenario.data;
  const entities = story.data ?? [];
  const ids = new Set(entities.map((s) => s.entity.id));
  const storyCases = (queue.data?.cases ?? []).filter(
    (c) => c.kind === "identity" && ids.has(c.entity_a) && c.entity_b !== null && ids.has(c.entity_b),
  );
  const storyRuns = (runs.data ?? [])
    .filter((r) => ids.has(r.subject.entity_a) || (r.subject.entity_b !== null && ids.has(r.subject.entity_b)))
    .sort((a, b) => a.id - b.id);
  const counterEntities = counter.data ?? [];
  const counterIds = new Set(counterEntities.map((s) => s.entity.id));
  const touchesCounter = (a: number, b: number | null) => counterIds.has(a) || (b !== null && counterIds.has(b));
  const counterCases = (queue.data?.cases ?? []).filter((c) => touchesCounter(c.entity_a, c.entity_b));
  const counterRuns = (runs.data ?? [])
    .filter((r) => touchesCounter(r.subject.entity_a, r.subject.entity_b))
    .sort((a, b) => a.id - b.id);
  const merged = entities.length === 1 ? entities[0] : undefined;
  const ingested = entities.some((s) => s.entity.records.some((r) => r.external_id === demo.new_evidence.external_id));

  return (
    <>
      <h1>Demonstration</h1>
      <p className="lede">
        New evidence changes a profile the system had honestly left open. Each act below uses the ordinary screens
        and the ordinary API; this page only puts the links in order and shows the current state.
      </p>
      <p className="notice notice-warn">
        <strong>{demo.disclosure}</strong> {demo.business} does not exist.{" "}
        {availability.data?.scripted && (
          <>
            This server runs a rule-based stand-in: <ScriptedBadge /> No model is called, and nothing it produces is
            an AI result.
          </>
        )}
        {availability.data?.available && availability.data.scripted === false && (
          <>
            This server calls the real model <code>{availability.data.model}</code>; each investigation costs money
            and its outcome is not known in advance.
          </>
        )}
        {availability.data && !availability.data.available && (
          <>No model is configured ({availability.data.reason}); investigations cannot be started.</>
        )}
      </p>

      <Section title="Current state" aside={<button onClick={refresh}>Refresh</button>}>
        {story.error && <ErrorNote message={story.error} />}
        {story.loading && !story.data && <Loading />}
        {story.data && <StoryState entities={entities} business={demo.business} />}
      </Section>

      <Section title="Act 1 · One business, two records of it">
        <p className="act-text">
          The older documents carry a tax id and the address <strong>{demo.old_address}</strong>. The newer ones carry{" "}
          <strong>{demo.new_address}</strong> and no tax id. The name matches, but a name alone is not enough to
          merge, so the rules leave the question open. Open both entities, look at their facts and source text, then
          start an investigation and read its trace.
        </p>
        {!ingested && (
          <OpenCases cases={storyCases} names={names} canStart={availability.data?.available === true} onChanged={refresh} />
        )}
        <RunList runs={storyRuns} />
      </Section>

      <Section title="Act 2 · New evidence arrives">
        <p className="act-text">
          A statement of change of principal office, filed with the registry. It is ingested through{" "}
          <code>POST /records</code>; only the entity it joins is recomputed.{" "}
          {ingested ? (
            <strong>This document is in the database now.</strong>
          ) : (
            <>It is not in the database yet.</>
          )}
        </p>
        <AddEvidenceForm names={names} initial={demo.new_evidence} onIngested={refresh} />
      </Section>

      <Section title="Act 3 · Investigate again">
        <p className="act-text">
          New evidence re-opens the question. Start the investigation again, then read the trace: which quote was
          cited, which checks the verifier ran, and whether the proposal was applied. Afterwards open the entity and
          compare its facts with act 1.
        </p>
        {ingested ? (
          <OpenCases cases={storyCases} names={names} canStart={availability.data?.available === true} onChanged={refresh} />
        ) : (
          <p className="quiet">The new document of act 2 has not been ingested yet.</p>
        )}
        {merged && storyRuns.some((r) => r.outcome === "applied") && (
          <p className="notice">
            The API now holds one entity for this name:{" "}
            <a href={`#/entities/${merged.entity.id}`}>open entity {merged.entity.id}</a> to see its facts, the
            highlighted source text and the evidence graph.
          </p>
        )}
      </Section>

      <Section title="Counter-example · questions that stay open">
        <p className="act-text">
          <strong>{demo.counterexample.business}.</strong> {demo.counterexample.note} Investigate them: whatever is
          proposed, the entities and facts below must be the same afterwards. An abstention is a result, not a
          failure.
        </p>
        {counter.error && <ErrorNote message={counter.error} />}
        {counter.data && <StoryState entities={counterEntities} business={demo.counterexample.business} />}
        {counterCases.length > 0 && (
          <OpenCases cases={counterCases} names={names} canStart={availability.data?.available === true} onChanged={refresh} />
        )}
        <RunList runs={counterRuns} />
      </Section>
    </>
  );
}

function StoryState({ entities, business }: { entities: StoryEntity[]; business: string }) {
  if (entities.length === 0) {
    return (
      <p className="notice notice-warn">
        No entity named like "{business}" is in this database. Run <code>python -m demo.load</code> first.
      </p>
    );
  }
  return (
    <>
      <p className="quiet">
        The API holds <strong>{entities.length}</strong> {entities.length === 1 ? "entity" : "entities"} for this
        business name.
      </p>
      <div className="story-entities">
        {entities.map(({ entity, facts }) => (
          <div key={entity.id} className="story-entity">
            <h3>
              <a href={`#/entities/${entity.id}`}>
                {entity.canonical_name ?? "unnamed"} (entity {entity.id})
              </a>
            </h3>
            <p className="quiet">
              {entity.records.length} record(s): {entity.records.map((r) => `${r.source_type} ${r.document_date}`).join(" · ")}
            </p>
            <table className="grid compact">
              <tbody>
                {facts.map((fact) => (
                  <tr key={fact.id}>
                    <td>
                      {fact.attribute.replace(/_/g, " ")} {fact.period && <span className="quiet">{fact.period}</span>}
                    </td>
                    <td>
                      <VerdictBadge status={fact.status} />
                    </td>
                    <td>
                      {fact.status === "RESOLVED" && fact.resolved_value !== null ? (
                        <span className="fact-value">{fact.resolved_value}</span>
                      ) : (
                        <span className="fact-novalue">no value</span>
                      )}
                      {fact.contradiction_type !== "NONE" && (
                        <span className="quiet"> {fact.contradiction_type.replace(/_/g, " ").toLowerCase()}</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}
      </div>
    </>
  );
}

function OpenCases(props: { cases: Case[]; names: EntityNames; canStart: boolean; onChanged: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function start(c: Case) {
    setBusy(true);
    setError(null);
    try {
      window.location.hash = `#/investigations/${(await api.startInvestigation(c)).id}`;
    } catch (failure) {
      setError(describeStartFailure(failure));
      props.onChanged();
    } finally {
      setBusy(false);
    }
  }

  if (props.cases.length === 0) {
    return (
      <p className="quiet">
        The queue holds no open question about this business right now (already investigated with nothing new since,
        or already decided).
      </p>
    );
  }
  return (
    <>
      {error && <p className="error-note">{error}</p>}
      {props.cases.map((c) => (
        <p key={`${c.kind}:${c.entity_a}:${c.entity_b}:${c.reconciliation_id}`} className="open-case">
          {c.kind === "identity" ? (
            <span>
              Open question: are <a href={`#/entities/${c.entity_a}`}>entity {c.entity_a}</a> and{" "}
              <a href={`#/entities/${c.entity_b}`}>entity {c.entity_b}</a> the same business?
            </span>
          ) : (
            <span>
              Open question: two sources disagree about a fact of{" "}
              <a href={`#/entities/${c.entity_a}`}>entity {c.entity_a}</a> — which value is right?
            </span>
          )}
          <button disabled={!props.canStart || busy} onClick={() => start(c)}>
            {busy ? "Starting…" : "Investigate"}
          </button>
        </p>
      ))}
    </>
  );
}

function RunList({ runs }: { runs: Investigation[] }) {
  if (runs.length === 0) return <p className="quiet">No investigation of this business has been run yet.</p>;
  return (
    <table className="grid compact">
      <thead>
        <tr>
          <th>Run</th>
          <th>By</th>
          <th>Proposed</th>
          <th>Outcome</th>
          <th>Verifier</th>
        </tr>
      </thead>
      <tbody>
        {runs.map((run) => (
          <tr key={run.id}>
            <td>
              <a href={`#/investigations/${run.id}`}>#{run.id} · open trace</a>
            </td>
            <td>{run.scripted ? <ScriptedBadge /> : <code>{run.model ?? run.adapter}</code>}</td>
            <td>{run.proposal ? <code>{run.proposal.decision}</code> : "—"}</td>
            <td>
              <OutcomeBadge outcome={run.outcome} status={run.status} />
            </td>
            <td className="quiet">
              {run.validation?.checks
                ? `${run.validation.checks.filter((c) => c.passed).length} of ${run.validation.checks.length} checks passed`
                : (run.validation?.note ?? "—")}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
