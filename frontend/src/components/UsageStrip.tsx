// What investigations have cost so far, against the budget. From GET /investigations/usage.
import { api, Usage } from "../api";
import { useLoad } from "../hooks";
import { formatInt, ScriptedBadge } from "./ui";

const usd = (v: number | null | undefined, digits = 2) => (v == null ? "—" : `$${v.toFixed(digits)}`);

export function UsageStrip({ refreshKey }: { refreshKey?: unknown }) {
  const usage = useLoad(api.usage, [refreshKey]);
  if (usage.error) {
    return <p className="quiet">Usage is not available from this API ({usage.error}).</p>;
  }
  if (!usage.data) return null;
  return <UsageView usage={usage.data} />;
}

function UsageView({ usage }: { usage: Usage }) {
  const { budget, totals } = usage;
  const share = budget.limit_usd ? Math.min(1, budget.spent_usd / budget.limit_usd) : 0;
  const exhausted = budget.remaining_usd !== null && budget.remaining_usd <= 0;
  return (
    <div className="usage" aria-label="Inference usage and budget">
      <div className="usage-cell usage-budget">
        <span className="usage-label">Inference budget (model runs, estimate)</span>
        <span className="usage-value">
          {usd(budget.spent_usd, 4)} of {usd(budget.limit_usd)} · {usd(budget.remaining_usd)} left
        </span>
        <span className={`meter ${exhausted ? "meter-full" : ""}`} role="img" aria-label={`${Math.round(share * 100)}% of budget used`}>
          <span style={{ width: `${Math.max(share * 100, share > 0 ? 1.5 : 0)}%` }} />
        </span>
      </div>
      <div className="usage-cell">
        <span className="usage-label">Running now</span>
        <span className="usage-value">
          {usage.running} of {usage.max_concurrent} allowed
        </span>
      </div>
      <div className="usage-cell">
        <span className="usage-label">Tokens in / out (all runs)</span>
        <span className="usage-value">
          {formatInt(totals.input_tokens)} / {formatInt(totals.output_tokens)}
        </span>
        {totals.cache_read_tokens + totals.cache_write_tokens > 0 && (
          <span className="quiet">
            cache read {formatInt(totals.cache_read_tokens)} · write {formatInt(totals.cache_write_tokens)}
          </span>
        )}
      </div>
      <div className="usage-cell usage-models">
        <span className="usage-label">By adapter</span>
        {usage.by_model.length === 0 && <span className="usage-value">no runs yet</span>}
        {usage.by_model.map((row) => (
          <span key={`${row.adapter}:${row.model}`} className="usage-value">
            {row.scripted ? <ScriptedBadge /> : <code>{row.model ?? row.adapter}</code>} {row.investigations} run(s),{" "}
            {row.scripted ? "no cost" : usd(row.estimated_cost_usd, 4)}
          </span>
        ))}
      </div>
    </div>
  );
}
