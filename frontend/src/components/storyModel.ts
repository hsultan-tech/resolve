// Pure derivations for the guided investigation: stored API state -> what the
// story shows. Nothing here invents a value. Every label is computed from an
// entity, a fact, a match score or a stored investigation event, and each
// function says which.
import { Check, InvestigationEvent, MatchEdge, Reconciliation } from "../api";
import { crossLinks, SceneEntity } from "./SceneGraph";
import { asArray, asNumber, asRecord, asString } from "./ui";

// ----------------------------------------------------------------- signals --
export type Tone = "match" | "differs" | "missing" | "conflict";

export interface Signal {
  key: string;
  label: string;
  tone: Tone;
  value: string;
  note: string;
}

const PAIR_FIELDS: [string, string][] = [
  ["name", "Legal name"],
  ["address", "Address"],
  ["tax_id", "Tax ID"],
  ["phone", "Phone"],
];

/** Before any investigation: what the stored match scores between the two identities say, field by field. */
export function pairSignals(scene: SceneEntity[]): { signals: Signal[]; pairs: number } {
  const edges: MatchEdge[] = crossLinks(scene).flatMap((link) => link.edges);
  if (edges.length === 0) return { signals: [], pairs: 0 };
  const signals = PAIR_FIELDS.map(([key, label]): Signal => {
    const weights: number[] = [];
    const notes = new Set<string>();
    for (const edge of edges) {
      const weight = asNumber(asRecord(edge.features.weights)?.[key]);
      if (weight !== null) weights.push(weight);
      const note = asString(asRecord(edge.features.notes)?.[key]);
      if (note) notes.add(note.replace(/_/g, " ").replace("=", " "));
    }
    const note = [...notes].join(", ");
    if (weights.length === 0) {
      return { key, label, tone: "missing", value: "Unavailable", note: "No pair of documents carries this on both sides, so it could not be compared." };
    }
    const up = weights.some((w) => w > 0);
    const down = weights.some((w) => w < 0);
    if (up && !down) return { key, label, tone: "match", value: "Match", note };
    if (down && !up) return { key, label, tone: "differs", value: "Differs", note };
    return { key, label, tone: "missing", value: "Mixed", note };
  });
  return { signals, pairs: edges.length };
}

const count = (v: unknown) => asArray(v).length;

/** During and after a run: the stored result of its `compare_identifiers` tool call. */
export function comparedSignals(result: Record<string, unknown>): Signal[] {
  const a = asRecord(result.entity_a) ?? {};
  const b = asRecord(result.entity_b) ?? {};
  const shared = asRecord(result.shared) ?? {};
  const out: Signal[] = [];
  const similarity = asNumber(result.best_name_similarity);
  if (similarity !== null) {
    out.push(
      similarity >= 0.999
        ? { key: "name", label: "Legal name", tone: "match", value: "Identical", note: "name similarity 1.00" }
        : { key: "name", label: "Legal name", tone: "missing", value: `Similarity ${similarity.toFixed(2)}`, note: "" },
    );
  }
  const fields: [string, string, string][] = [
    ["addresses", "Address", "address"],
    ["tax_ids", "Tax ID", "tax ID"],
    ["phones", "Phone", "phone number"],
  ];
  for (const [key, label, noun] of fields) {
    const [na, nb, ns] = [count(a[key]), count(b[key]), count(shared[key])];
    if (ns > 0) out.push({ key, label, tone: "match", value: "Shared", note: `both identities show the same ${noun}` });
    else if (key === "tax_ids" && result.different_tax_ids === true) out.push({ key, label, tone: "conflict", value: "Conflict", note: "the identities carry different tax IDs" });
    else if (na > 0 && nb > 0) out.push({ key, label, tone: "differs", value: "Differs", note: `each identity shows a different ${noun}` });
    else if (na > 0 || nb > 0) out.push({ key, label, tone: "missing", value: "One side only", note: `only one identity has a ${noun} on file` });
    else out.push({ key, label, tone: "missing", value: "Not on file", note: `no document gives a ${noun}` });
  }
  return out;
}

// ------------------------------------------------------------------- beats --
/** One understandable step of a run, cut from its stored events. */
export type Beat =
  | { kind: "opened"; seq: number; entities: number[]; records: number[] }
  | { kind: "compare"; seq: number; result: Record<string, unknown> }
  | { kind: "read"; seq: number; recordId: number; entityId: number | null }
  | { kind: "quote"; seq: number; recordId: number | null; quote: string; accepted: boolean; mentions: number[] }
  | { kind: "tool"; seq: number; name: string; failed: boolean }
  | { kind: "proposal"; seq: number; decision: string; rationale: string }
  | { kind: "check"; seq: number; check: Check; index: number; total: number }
  | { kind: "verdict"; seq: number; accepted: boolean; action: string }
  | { kind: "outcome"; seq: number; outcome: string; applied: Record<string, unknown> | null }
  | { kind: "error"; seq: number; message: string };

interface Call {
  name: string;
  arguments: Record<string, unknown>;
}

export function toBeats(events: InvestigationEvent[]): Beat[] {
  const beats: Beat[] = [];
  let calls = new Map<string, Call>(); // the calls of the latest model turn, by id
  for (const event of events) {
    const p = event.payload;
    const seq = event.seq;
    if (event.type === "case_opened") {
      beats.push({ kind: "opened", seq, entities: asArray(p.subject_entities).map(Number), records: asArray(p.records_in_scope).map(Number) });
    } else if (event.type === "model_turn") {
      calls = new Map();
      for (const raw of asArray(p.tool_calls)) {
        const call = asRecord(raw);
        const id = asString(call?.id);
        if (call && id) calls.set(id, { name: asString(call.name) ?? "", arguments: asRecord(call.arguments) ?? {} });
      }
    } else if (event.type === "tool_result") {
      const name = asString(p.name) ?? "";
      const result = asRecord(p.result) ?? {};
      const failed = p.is_error === true;
      if (failed) beats.push({ kind: "tool", seq, name, failed });
      else if (name === "compare_identifiers") beats.push({ kind: "compare", seq, result });
      else if (name === "get_record") {
        const recordId = asNumber(result.record_id);
        if (recordId !== null) beats.push({ kind: "read", seq, recordId, entityId: asNumber(result.entity_id) });
      } else if (name === "submit_evidence") {
        const args = calls.get(asString(p.call_id) ?? "")?.arguments ?? {};
        const found = asRecord(result.identifiers_of_the_other_entity_found_in_quote) ?? {};
        beats.push({
          kind: "quote",
          seq,
          recordId: asNumber(args.record_id),
          quote: asString(args.quote) ?? "",
          accepted: result.accepted === true,
          // The tool names every other identity; only one with something found in the quote counts.
          mentions: Object.entries(found)
            .filter(([, hit]) => Object.values(asRecord(hit) ?? {}).some((values) => asArray(values).length > 0))
            .map(([id]) => Number(id))
            .filter(Number.isFinite),
        });
      } else if (name !== "propose_relationship" && name !== "propose_claim_resolution") {
        beats.push({ kind: "tool", seq, name, failed });
      }
    } else if (event.type === "model_error") {
      beats.push({ kind: "error", seq, message: asString(p.error) ?? asString(p.message) ?? "the model call failed" });
    } else if (event.type === "proposal") {
      beats.push({ kind: "proposal", seq, decision: asString(p.decision) ?? "", rationale: asString(p.rationale) ?? "" });
    } else if (event.type === "validation") {
      const checks = asArray(p.checks)
        .map((c) => asRecord(c))
        .filter((c): c is Record<string, unknown> => c !== null)
        .map((c): Check => ({ name: asString(c.name) ?? "", passed: c.passed === true, detail: asString(c.detail) ?? "" }));
      checks.forEach((check, index) => beats.push({ kind: "check", seq, check, index, total: checks.length }));
      if (asString(p.error)) beats.push({ kind: "error", seq, message: asString(p.error) ?? "" });
      beats.push({ kind: "verdict", seq, accepted: p.accepted === true, action: asString(p.action) ?? "none" });
    } else if (event.type === "outcome") {
      beats.push({ kind: "outcome", seq, outcome: asString(p.outcome) ?? "", applied: asRecord(p.applied) });
    }
  }
  return beats;
}

/** How long a beat stays the newest thing on screen before the next stored one is shown. */
export function dwell(beat: Beat): number {
  switch (beat.kind) {
    case "opened":
      return 650;
    case "compare":
      return 1300;
    case "read":
      return 520;
    case "quote":
      return beat.mentions.length > 0 ? 1700 : 1000;
    case "proposal":
      return 1500;
    case "check":
      return 620;
    case "verdict":
      return 900;
    default:
      return 350;
  }
}

// ------------------------------------------------------------------- faces --
export interface Face {
  name: string; // the business name, as most of its documents write it
  street: string | null; // first line of the published address, as a document writes it
  place: string | null;
  address: string | null;
  years: string;
}

function commonest(values: string[]): string | null {
  const counts = new Map<string, number>();
  for (const v of values) counts.set(v, (counts.get(v) ?? 0) + 1);
  const ranked = [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  return ranked[0]?.[0] ?? null;
}

const longest = (values: string[]) => [...values].sort((a, b) => b.length - a.length || a.localeCompare(b))[0] ?? null;

export function yearsOf(dates: string[]): string {
  const years = dates.map((d) => d.slice(0, 4)).filter((y) => /^\d{4}$/.test(y)).sort();
  const first = years[0];
  const last = years[years.length - 1];
  if (!first || !last) return "";
  return first === last ? first : `${first}–${last}`;
}

export function splitAddress(address: string | null): { street: string | null; place: string | null } {
  if (!address) return { street: null, place: null };
  const parts = address.split(",").map((p) => p.trim());
  return { street: parts[0] ?? null, place: parts[1] ?? null };
}

const factOf = (facts: Reconciliation[], attribute: string) => facts.find((f) => f.attribute === attribute && f.status === "RESOLVED") ?? null;

/** How an identity is named on the canvas: by quotes from its own documents. */
export function faceOf(s: SceneEntity): Face {
  const name = commonest(factOf(s.facts, "legal_name")?.supporting.map((e) => e.quote) ?? []) ?? s.entity.canonical_name ?? `Entity ${s.entity.id}`;
  const address = longest(factOf(s.facts, "address")?.supporting.map((e) => e.quote) ?? []);
  return { name, address, ...splitAddress(address), years: yearsOf(s.entity.records.map((r) => r.document_date)) };
}

// ----------------------------------------------------------------- history --
export interface Former {
  entityId: number;
  recordIds: number[];
  address: string | null;
  years: string;
}

/** The identities as the run found them: each `get_record` result names the entity that held the record then. */
export function formerIdentities(beats: Beat[], merged: SceneEntity | null): Former[] {
  const groups = new Map<number, number[]>();
  for (const beat of beats) {
    if (beat.kind !== "read" || beat.entityId === null) continue;
    const list = groups.get(beat.entityId) ?? [];
    if (!list.includes(beat.recordId)) list.push(beat.recordId);
    groups.set(beat.entityId, list);
  }
  const addressFact = merged?.facts.find((f) => f.attribute === "address") ?? null;
  const claims = addressFact ? [...addressFact.supporting, ...addressFact.conflicting] : [];
  return [...groups.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([entityId, recordIds]) => ({
      entityId,
      recordIds,
      address: longest(claims.filter((c) => recordIds.includes(c.record_id)).map((c) => c.quote)),
      years: yearsOf((merged?.entity.records ?? []).filter((r) => recordIds.includes(r.id)).map((r) => r.document_date)),
    }));
}

// ---------------------------------------------------------------- document --
export interface Mention {
  start: number;
  end: number;
  quote: string;
  attribute: string;
  fromRecord: number;
  fromType: string;
  entityId: number;
}

const IDENTIFIERS = ["address", "phone", "tax_id"];

/**
 * Passages of `text` that repeat, character for character, an identifier another
 * identity publishes and this one does not. A literal text match, nothing more:
 * whether it ties the identities together is the verifier's decision.
 */
export function crossMentions(text: string, ownEntityId: number | null, scene: SceneEntity[]): Mention[] {
  const own = scene.find((s) => s.entity.id === ownEntityId) ?? null;
  const lower = text.toLowerCase();
  const out: Mention[] = [];
  for (const other of scene) {
    if (other.entity.id === ownEntityId) continue;
    for (const fact of other.facts) {
      if (fact.status !== "RESOLVED" || !IDENTIFIERS.includes(fact.attribute)) continue;
      const ownValue = own?.facts.find((f) => f.attribute === fact.attribute && f.period === fact.period)?.resolved_value ?? null;
      if (ownValue === fact.resolved_value) continue;
      for (const claim of fact.supporting) {
        if (claim.quote.length < 6) continue;
        const start = lower.indexOf(claim.quote.toLowerCase());
        if (start < 0 || out.some((m) => m.start === start && m.entityId === other.entity.id)) continue;
        out.push({ start, end: start + claim.quote.length, quote: text.slice(start, start + claim.quote.length), attribute: fact.attribute, fromRecord: claim.record_id, fromType: claim.source_type, entityId: other.entity.id });
      }
    }
  }
  return out;
}

export interface Span {
  start: number;
  end: number;
  kind: "claim" | "mention" | "cited";
}
const RANK = { claim: 1, mention: 2, cited: 3 };

/** Cut the text at every span boundary; each piece takes its strongest span. */
export function cut(text: string, spans: Span[]): { text: string; kind: Span["kind"] | null }[] {
  const valid = spans.filter((s) => s.start >= 0 && s.end > s.start && s.end <= text.length);
  const edges = [...new Set([0, text.length, ...valid.flatMap((s) => [s.start, s.end])])].sort((a, b) => a - b);
  return edges.slice(0, -1).map((from, i) => {
    const to = edges[i + 1] ?? text.length;
    const covering = valid.filter((s) => s.start <= from && s.end >= to).sort((a, b) => RANK[b.kind] - RANK[a.kind]);
    return { text: text.slice(from, to), kind: covering[0]?.kind ?? null };
  });
}

// ------------------------------------------------------------------- words --
/** A verifier check in plain words. The stored name and detail are shown beside it. */
const CHECK_WORDS: Record<string, string> = {
  evidence: "The quoted passage exists in the stored document",
  cannot_link: "Nothing forbids the link, such as two different tax IDs",
  names_compatible: "The business names are compatible",
  cross_reference: "The passage names an identifier of the other identity",
  evidence_authority: "The source is trusted for this kind of link",
  abstained: "Nothing was proposed, so there is nothing to apply",
};
export const checkWords = (name: string) => CHECK_WORDS[name] ?? name.replace(/_/g, " ");

const DECISION_WORDS: Record<string, string> = {
  same_entity: "These are the same business",
  different_entities: "These are different businesses",
  undetermined: "Cannot tell from these documents",
};
export const decisionWords = (decision: string) => DECISION_WORDS[decision] ?? decision.replace(/_/g, " ");

export function longDate(iso: string): string {
  const d = new Date(`${iso}T00:00:00`);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString("en-US", { year: "numeric", month: "short", day: "numeric" });
}
