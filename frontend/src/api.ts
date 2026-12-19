// Typed access to the Resolve API.
//
// Every type here mirrors a Pydantic model in `resolve/models.py` (same field
// names). If you change a model there, change it here. Nothing in this app
// invents data: every value on screen came from one of these calls.

const BASE = "/api"; // forwarded to the API by Vite (see vite.config.ts)

// ---------------------------------------------------------------- entities --
export interface EntitySummary {
  id: number;
  canonical_name: string | null;
  record_count: number;
  unresolved_count: number;
}

export interface RecordSummary {
  id: number;
  source_type: string;
  source_system: string;
  external_id: string;
  document_date: string;
  name_raw: string | null;
}

export interface RecordOut extends RecordSummary {
  raw_text: string;
  content_hash: string;
  entity_id: number | null;
}

export interface MatchEdge {
  record_a: number;
  record_b: number;
  score: number;
  decision: "match" | "possible" | "conflict" | string;
  features: Record<string, unknown>;
}

export interface EntityOut {
  id: number;
  canonical_name: string | null;
  records: RecordSummary[];
  match_edges: MatchEdge[];
}

// ---------------------------------------------------------- reconciliation --
export interface EvidenceChecks {
  span: boolean; // the quote is exactly the text at the stored offsets
  value: boolean; // re-reading the quote reproduces the claimed value
  hash: boolean; // the source document is unchanged since ingestion
}

export interface Evidence {
  claim_id: number;
  record_id: number;
  source_type: string;
  source_system: string;
  document_date: string;
  value: string;
  quote: string;
  span_start: number;
  span_end: number;
  verified: boolean;
  checks: EvidenceChecks;
}

export interface Candidate {
  value: string;
  score: number;
  claim_ids: number[];
}

export type Verdict = "RESOLVED" | "UNRESOLVED" | "INSUFFICIENT_EVIDENCE";

export interface Reconciliation {
  id: number;
  entity_id: number;
  attribute: string;
  period: string;
  status: Verdict | string;
  contradiction_type: string;
  resolved_value: string | null; // present only when status is RESOLVED
  rule: string;
  rationale: string;
  candidates: Candidate[];
  supporting: Evidence[];
  conflicting: Evidence[];
}

export interface Stats {
  records: number;
  entities: number;
  claims: number;
  match_edges: Record<string, number>;
  reconciliations_by_status: Record<string, number>;
  reconciliations_by_contradiction: Record<string, number>;
  data_disclosure: string;
}

// ------------------------------------------------------------------- graph --
export interface GraphNode {
  id: string; // "record:12" | "value:88" | "entity:7"
  type: "record" | "value" | "entity" | string;
  label: string;
  data: Record<string, unknown>;
}

export interface GraphEdge {
  source: string;
  target: string;
  type: "match" | "possible" | "conflict" | "asserts" | "verified_link" | string;
  data: Record<string, unknown>;
}

export interface Graph {
  entity_id: number;
  nodes: GraphNode[];
  edges: GraphEdge[];
}

// ---------------------------------------------------------- investigations --
export interface Case {
  kind: "identity" | "claim" | string;
  entity_a: number;
  entity_b: number | null; // identity cases
  reconciliation_id: number | null; // claim cases
}

export interface Queue {
  funnel: Record<string, Record<string, number>>;
  cases: Case[];
}

export interface Availability {
  available: boolean;
  adapter: string | null;
  model: string | null;
  scripted: boolean | null;
  reason: string | null;
}

export interface ProposalEvidence {
  id: string;
  record_id: number;
  quote: string;
  span_start: number;
  accepted: boolean;
  reason: string;
  injection_signals: string[];
}

export interface Proposal {
  kind: string; // relationship | claim_resolution
  decision: string;
  value: string | null;
  rationale: string;
  evidence_ids: string[];
  evidence?: ProposalEvidence[];
}

export interface Check {
  name: string;
  passed: boolean;
  detail: string;
}

export interface Validation {
  accepted?: boolean;
  action?: string;
  basis?: string;
  applied?: unknown;
  checks?: Check[];
  error?: string; // set when the run itself failed
  note?: string;
}

export interface Investigation {
  id: number;
  kind: string;
  subject: Case;
  adapter: string;
  model: string | null;
  scripted: boolean; // true = scripted test adapter. NOT a model.
  status: "running" | "completed" | string;
  termination: string | null;
  outcome: "applied" | "rejected" | "abstained" | "failed" | string | null;
  proposal: Proposal | null;
  validation: Validation | null;
  steps: number;
  tool_calls: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number | null; // estimate from list prices; null for scripted runs
  latency_ms: number | null;
  started_at: string;
  finished_at: string | null;
}

// One stored step of an investigation. `payload` depends on `type`:
// case_opened | model_turn | tool_result | model_error | proposal |
// terminated | validation | outcome
export interface InvestigationEvent {
  seq: number;
  type: string;
  payload: Record<string, unknown>;
  at: string;
}

// ----------------------------------------------------------------- fetching --
export class ApiError extends Error {
  constructor(
    public status: number,
    public body: unknown,
  ) {
    super(describeError(status, body));
  }
}

function describeError(status: number, body: unknown): string {
  if (body && typeof body === "object") {
    const b = body as Record<string, unknown>;
    if (typeof b.detail === "string") return `${status}: ${b.detail}`;
    if (typeof b.error === "string") return `${status}: ${b.error}`;
  }
  return `request failed with status ${status}`;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(BASE + path, init);
  const text = await response.text();
  let body: unknown = text;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    /* not JSON: keep the text (for example when the API is not running) */
  }
  if (!response.ok) throw new ApiError(response.status, body);
  return body as T;
}

const query = (params: Record<string, string | number | undefined>) => {
  const pairs = Object.entries(params).filter(([, v]) => v !== undefined && v !== "");
  return pairs.length ? "?" + new URLSearchParams(pairs.map(([k, v]) => [k, String(v)])) : "";
};

export const api = {
  stats: () => request<Stats>("/stats"),

  entities: (q?: string, limit = 200) => request<EntitySummary[]>("/entities" + query({ q, limit })),
  entity: (id: number) => request<EntityOut>(`/entities/${id}`),
  entityReconciliations: (id: number) => request<Reconciliation[]>(`/entities/${id}/reconciliations`),
  entityGraph: (id: number) => request<Graph>(`/entities/${id}/graph`),
  record: (id: number) => request<RecordOut>(`/records/${id}`),

  availability: () => request<Availability>("/investigations/availability"),
  queue: (limit = 50) => request<Queue>("/investigations/queue" + query({ limit })),
  investigations: (limit = 200) => request<Investigation[]>("/investigations" + query({ limit })),
  investigation: (id: number) => request<Investigation>(`/investigations/${id}`),
  events: (id: number, after = 0) =>
    request<InvestigationEvent[]>(`/investigations/${id}/events` + query({ after })),

  /** Start one investigation. Returns at once (202); follow it with `events`.
   *  Throws ApiError(503) when no model credentials are configured. */
  startInvestigation: (c: Case) =>
    request<Investigation>("/investigations", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(c),
    }),
};
