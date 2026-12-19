// A recorded live demonstration, shown apart from the evaluation.
//
// `live_demonstrations` in /measured.json (written by evaluation.summary) holds
// one real-model run of the hand-written demo scenario. It is NOT a benchmark:
// no truth file, nothing scored, so this section shows no recall or precision
// and never sits inside a benchmark table. Every value below is read from the
// file; a missing field is shown as "—".
import { Badge, formatDuration, formatInt, usd } from "./ui";

export interface LiveDemoRun {
  act?: string;
  investigation_id?: number;
  question?: string;
  outcome?: string | null;
  estimated_cost_usd?: number | null;
  model_turns?: number;
  tool_calls?: number;
  latency_ms?: number | null;
  quotes_cited?: number;
  verifier?: { accepted?: boolean; checks_passed?: number; checks_total?: number } | null;
}

export interface LiveDemo {
  kind?: string;
  is_benchmark?: boolean;
  title?: string;
  what_it_is_not?: string;
  what_it_shows?: string;
  engine?: string;
  model?: string;
  prompt_version?: string;
  run_on?: string;
  command?: string;
  file?: string;
  budget?: { limit_usd?: number | null; spent_usd?: number | null } | null;
  totals?: { investigations?: number; input_tokens?: number; output_tokens?: number; cache_read_tokens?: number; cache_write_tokens?: number; estimated_cost_usd?: number | null } | null;
  outcomes?: Record<string, number> | null;
  runs?: LiveDemoRun[] | null;
}

const num = (v: number | null | undefined) => (typeof v === "number" ? formatInt(v) : "—");

export function LiveDemonstrations({ demos }: { demos?: LiveDemo[] | null }) {
  if (!demos || demos.length === 0) return null;
  return (
    <>
      {demos.map((demo, i) => (
        <section className="ev-set ev-demo" key={demo.file ?? i}>
          <header className="ev-set-head">
            <h2>{demo.title ?? "Live demonstration"}</h2>
            <span className="ev-set-meta">
              <Badge tone="warn">demonstration, not an evaluation</Badge>
              {demo.model && (
                <span>
                  <code>{demo.model}</code>
                </span>
              )}
              {demo.prompt_version && <span>prompt {demo.prompt_version}</span>}
              {demo.engine && <span>{demo.engine}</span>}
              {demo.run_on && <span>{demo.run_on}</span>}
            </span>
          </header>
          {demo.what_it_is_not && <p className="ev-note">{demo.what_it_is_not}</p>}
          {demo.what_it_shows && <p className="ev-note">{demo.what_it_shows}</p>}

          <dl className="ev-stats">
            <div className="ev-stat">
              <dt>Estimated inference cost</dt>
              <dd>{usd(demo.totals?.estimated_cost_usd, 4)}</dd>
              <dd className="ev-stat-sub">of a {usd(demo.budget?.limit_usd)} budget, from list prices, not an invoice</dd>
            </div>
            <div className="ev-stat">
              <dt>Investigations</dt>
              <dd>{num(demo.totals?.investigations)}</dd>
              <dd className="ev-stat-sub">
                {Object.entries(demo.outcomes ?? {})
                  .map(([outcome, n]) => `${n} ${outcome}`)
                  .join(", ") || "—"}
              </dd>
            </div>
            <div className="ev-stat">
              <dt>Tokens in / out</dt>
              <dd>
                {num(demo.totals?.input_tokens)} / {num(demo.totals?.output_tokens)}
              </dd>
              <dd className="ev-stat-sub">
                cache read {num(demo.totals?.cache_read_tokens)}, written {num(demo.totals?.cache_write_tokens)}
              </dd>
            </div>
          </dl>

          {demo.runs && demo.runs.length > 0 && (
            <div className="ev-scroll">
              <table className="grid ev-table">
                <thead>
                  <tr>
                    <th>Step of the scenario</th>
                    <th>Outcome</th>
                    <th>Verifier</th>
                    <th className="num">Model turns</th>
                    <th className="num">Tool calls</th>
                    <th className="num">Quotes cited</th>
                    <th className="num">Latency</th>
                    <th className="num">Est. cost</th>
                  </tr>
                </thead>
                <tbody>
                  {demo.runs.map((run, index) => (
                    <tr key={run.investigation_id ?? index}>
                      <td>{run.act ?? `run ${run.investigation_id ?? index + 1}`}</td>
                      <td>
                        <Badge tone={run.outcome === "applied" ? "good" : run.outcome === "rejected" || run.outcome === "failed" ? "bad" : "muted"}>{run.outcome ?? "no outcome"}</Badge>
                      </td>
                      <td>{run.verifier ? `${run.verifier.accepted ? "accepted" : "declined"} · ${run.verifier.checks_passed ?? "—"} of ${run.verifier.checks_total ?? "—"} checks` : "nothing to verify"}</td>
                      <td className="num">{num(run.model_turns)}</td>
                      <td className="num">{num(run.tool_calls)}</td>
                      <td className="num">{num(run.quotes_cited)}</td>
                      <td className="num">{formatDuration(run.latency_ms ?? null)}</td>
                      <td className="num">{usd(run.estimated_cost_usd, 4)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="quiet ev-scale-prov">
            {demo.file && (
              <>
                File <code>{demo.file}</code>.{" "}
              </>
            )}
            {demo.command && (
              <>
                Command: <code>{demo.command}</code>
              </>
            )}
          </p>
        </section>
      ))}
    </>
  );
}
