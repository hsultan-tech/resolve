// Turning a refused "start investigation" into a sentence. Every number in the
// message comes from the API's answer; nothing is guessed here.
import { ApiError, errorFields } from "../api";

const usd = (v: unknown) => (typeof v === "number" ? `$${v.toFixed(2)}` : "an unknown amount");

export function describeStartFailure(failure: unknown): string {
  if (!(failure instanceof ApiError)) return failure instanceof Error ? failure.message : String(failure);
  const body = errorFields(failure.body);
  const code = typeof body.error === "string" ? body.error : "";
  if (failure.status === 503) {
    const reason = typeof body.reason === "string" ? ` The API reports: ${body.reason}.` : "";
    return `Not started (503 ${code || "investigation_unavailable"}): no model is configured.${reason} Nothing is simulated in its place.`;
  }
  if (failure.status === 429) {
    return `Not started (429 ${code || "too_many_running"}): ${String(body.running ?? "?")} investigation(s) are already running and the limit is ${String(body.max_concurrent ?? "?")}. Wait for one to finish, then try again.`;
  }
  if (failure.status === 409 && code === "budget_exhausted") {
    return `Not started (409 budget_exhausted): estimated spend is ${usd(body.spent_usd)} of a ${usd(body.limit_usd)} budget. Raise RESOLVE_INVESTIGATION_BUDGET_USD on the server to continue.`;
  }
  if (failure.status === 422 && code === "unknown_model") {
    return `Not started (422 unknown_model): the server does not offer the model "${String(body.model ?? "")}".`;
  }
  return `Not started. ${failure.message}`;
}
