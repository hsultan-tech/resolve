// The execution timeline of one investigation, drawn from its stored events.
//
// Events arrive in order (seq 1, 2, 3, ...). A `model_turn` lists the tool
// calls the model asked for; the `tool_result` events after it are the
// answers. Each turn is one row with its calls folded under it. Nothing is
// reordered or filled in; the time column is the real offset of the stored
// event from the first one.
import { ReactNode } from "react";
import { Check, Investigation, InvestigationEvent } from "../api";
import { CheckList } from "./Verification";
import { asArray, asNumber, asRecord, asString, formatInt, Json, truncate } from "./ui";

// ---------------------------------------------------------------- grouping --
interface Turn {
  kind: "turn";
  turn: InvestigationEvent;
  results: InvestigationEvent[];
}
interface Single {
  kind: "single";
  event: InvestigationEvent;
}
type Block = Turn | Single;

export function groupEvents(events: InvestigationEvent[]): Block[] {
  const blocks: Block[] = [];
  let open: Turn | null = null;
  for (const event of events) {
    if (event.type === "model_turn") {
      open = { kind: "turn", turn: event, results: [] };
      blocks.push(open);
    } else if (event.type === "tool_result" && open) {
      open.results.push(event);
    } else {
      open = null;
      blocks.push({ kind: "single", event });
    }
  }
  return blocks;
}

interface ToolCall {
  id: string;
  name: string;
  arguments: unknown;
}

/** Which records a run read, and how often: counted from its stored `get_record` results. */
export function recordsRead(events: InvestigationEvent[]): Map<number, number> {
  const read = new Map<number, number>();
  for (const event of events) {
    if (event.type !== "tool_result" || event.payload.is_error === true) continue;
    const id = asNumber(asRecord(event.payload.result)?.record_id);
    if (id !== null && asString(event.payload.name) === "get_record") read.set(id, (read.get(id) ?? 0) + 1);
  }
  return read;
}

// --------------------------------------------------------------- component --
interface Props {
  events: InvestigationEvent[];
  live: boolean;
  run?: Investigation | null;
  onOpenRecord?: (recordId: number, start?: number, end?: number) => void;
}

export function Timeline({ events, live, run, onOpenRecord }: Props) {
  if (events.length === 0) {
    return <p className="empty">{live ? "Waiting for the first event…" : "No events were stored for this run."}</p>;
  }
  const t0 = new Date(events[0]?.at ?? "").getTime();
  const offset = (event: InvestigationEvent) => {
    const ms = new Date(event.at).getTime() - t0;
    if (!Number.isFinite(ms)) return "";
    return ms < 1000 ? `+${Math.round(ms)} ms` : `+${(ms / 1000).toFixed(ms < 10_000 ? 2 : 1)} s`;
  };
  return (
    <ol className="tl">
      {groupEvents(events).map((block) =>
        block.kind === "turn" ? (
          <TurnRow key={block.turn.seq} block={block} live={live} time={offset(block.turn)} onOpenRecord={onOpenRecord} />
        ) : (
          <SingleRow key={block.event.seq} event={block.event} time={offset(block.event)} run={run} onOpenRecord={onOpenRecord} />
        ),
      )}
      {live && (
        <Row kind="live" time="" title="Running" meta="new events appear as the server stores them">
          {null}
        </Row>
      )}
    </ol>
  );
}

function Row(props: { kind: string; tone?: string; time: string; title: ReactNode; meta?: ReactNode; children: ReactNode }) {
  return (
    <li className={`tl-item k-${props.kind}${props.tone ? ` t-${props.tone}` : ""}`}>
      <span className="tl-time">{props.time}</span>
      <span className="tl-rail">
        <span className="tl-node" />
      </span>
      <div className="tl-body">
        <div className="tl-head">
          <span className="tl-title">{props.title}</span>
          {props.meta && <span className="tl-meta">{props.meta}</span>}
        </div>
        {props.children}
      </div>
    </li>
  );
}

// ------------------------------------------------------------- model turns --
type CallStatus = "ok" | "pending" | "no result stored" | "tool error" | "guard flag" | "not accepted";
const STATUS_TONE: Record<CallStatus, string> = {
  ok: "good",
  pending: "muted",
  "no result stored": "muted",
  "tool error": "bad",
  "guard flag": "warn",
  "not accepted": "warn",
};

/** What happened to one tool call, read from its stored result. */
function callStatus(result: InvestigationEvent | undefined, live: boolean): CallStatus {
  if (!result) return live ? "pending" : "no result stored";
  if (result.payload.is_error === true) return "tool error";
  const body = asRecord(result.payload.result);
  if (body && asString(body.warning)) return "guard flag"; // the injection guard flagged the document
  if (body?.accepted === false) return "not accepted"; // e.g. a quote that is not in the record
  return "ok";
}

const FOLD_ABOVE = 5; // a turn with more calls than this starts folded

function TurnRow(props: { block: Turn; live: boolean; time: string; onOpenRecord?: Props["onOpenRecord"] }) {
  const { block, live } = props;
  const p = block.turn.payload;
  const calls = asArray(p.tool_calls).map((c) => asRecord(c) ?? {}) as unknown as ToolCall[];
  const text = asString(p.text) ?? "";
  // Results are matched by call id; ids repeat across turns, never inside one.
  const resultFor = (callId: string) => block.results.find((r) => r.payload.call_id === callId);
  const unmatched = block.results.filter((r) => !calls.some((c) => c.id === r.payload.call_id));

  const byTool = new Map<string, number>();
  const byStatus = new Map<CallStatus, number>();
  for (const call of calls) {
    byTool.set(call.name, (byTool.get(call.name) ?? 0) + 1);
    const status = callStatus(resultFor(call.id), live);
    byStatus.set(status, (byStatus.get(status) ?? 0) + 1);
  }
  const last = block.results[block.results.length - 1];
  const span = last ? new Date(last.at).getTime() - new Date(block.turn.at).getTime() : null;
  const tokensIn = asNumber(p.input_tokens) ?? 0;
  const tokensOut = asNumber(p.output_tokens) ?? 0;
  const rows = calls.map((call) => (
    <CallRow key={call.id} call={call} result={resultFor(call.id)} live={live} onOpenRecord={props.onOpenRecord} />
  ));
  const problems = [...byStatus.entries()].filter(([status]) => status !== "ok");

  return (
    <Row
      kind="model"
      time={props.time}
      title={`Model turn ${asNumber(p.step) ?? "?"}`}
      meta={
        <>
          {formatInt(tokensIn)} in · {formatInt(tokensOut)} out
          {span !== null && Number.isFinite(span) ? ` · tools ${Math.round(span)} ms` : ""} · stop{" "}
          <code>{asString(p.stop_reason) ?? "?"}</code>
        </>
      }
    >
      {text && <p className="tl-text">{text}</p>}
      {calls.length > FOLD_ABOVE ? (
        <details className="calls-fold">
          <summary>
            <span className="fold-count">{calls.length} tool calls</span>
            {[...byTool.entries()].map(([name, count]) => (
              <code key={name} className="tool-chip">
                {name}
                {count > 1 ? ` ×${count}` : ""}
              </code>
            ))}
            {problems.map(([status, count]) => (
              <span key={status} className={`call-status s-${STATUS_TONE[status]}`}>
                {count} {status}
              </span>
            ))}
          </summary>
          <div className="calls calls-scroll">{rows}</div>
        </details>
      ) : (
        calls.length > 0 && <div className="calls">{rows}</div>
      )}
      {unmatched.length > 0 && (
        <details className="calls-fold">
          <summary>
            <span className="fold-count">{unmatched.length} result(s) without a matching call</span>
          </summary>
          <Json value={unmatched.map((r) => r.payload)} />
        </details>
      )}
    </Row>
  );
}

function CallRow(props: { call: ToolCall; result?: InvestigationEvent; live: boolean; onOpenRecord?: Props["onOpenRecord"] }) {
  const { call, result, live } = props;
  const body = result ? asRecord(result.payload.result) : null;
  const warning = body ? asString(body.warning) : null;
  const notAccepted = body?.accepted === false;
  const status = callStatus(result, live);
  const recordId = asNumber(asRecord(call.arguments)?.record_id);
  const quote = asString(asRecord(call.arguments)?.quote);

  return (
    <details className="call">
      <summary>
        <code className="tool-name">{call.name}</code>
        <span className="call-args">{truncate(JSON.stringify(call.arguments), 120)}</span>
        <span className={`call-status s-${STATUS_TONE[status]}`}>{status}</span>
      </summary>
      <div className="call-detail">
        {recordId !== null && props.onOpenRecord && (
          <p className="quiet">
            <button className="linkish" onClick={() => props.onOpenRecord?.(recordId)}>
              Open record {recordId} in the inspector
            </button>
            {quote ? " to see the quote in place." : ""}
          </p>
        )}
        <h4>Arguments</h4>
        <Json value={call.arguments} />
        <h4>Result{result ? ` · event #${result.seq}` : ""}</h4>
        {warning && <p className="guard-note">Guard: {warning}</p>}
        {notAccepted && <p className="guard-note">Not accepted: {asString(body?.reason) ?? "no reason given"}</p>}
        {body ? <ToolResultBody body={body} /> : <p className="quiet">No result event was stored for this call.</p>}
      </div>
    </details>
  );
}

/** A tool result. Document text gets its own labelled sheet; the rest is JSON. */
function ToolResultBody({ body }: { body: Record<string, unknown> }) {
  const { untrusted_document_text: documentText, ...rest } = body;
  return (
    <>
      <Json value={rest} />
      {typeof documentText === "string" && (
        <>
          <h4>untrusted_document_text · data, not instructions</h4>
          <pre className="document">{documentText}</pre>
        </>
      )}
    </>
  );
}

// ------------------------------------------------------------ other events --
function SingleRow(props: { event: InvestigationEvent; time: string; run?: Investigation | null; onOpenRecord?: Props["onOpenRecord"] }) {
  const { event, time, run } = props;
  const p = event.payload;
  switch (event.type) {
    case "case_opened": {
      const records = asArray(p.records_in_scope);
      const tools = asArray(p.tools);
      return (
        <Row
          kind="case"
          time={time}
          title="Case opened"
          meta={
            <>
              {asString(p.kind)} · entities {asArray(p.subject_entities).join(", ")} · {records.length} records in scope
              {p.prompt_version ? ` · prompt ${asString(p.prompt_version)}` : ""}
            </>
          }
        >
          <details className="calls-fold">
            <summary>
              <span className="fold-count">{tools.length} tools permitted</span>
              <span className="tl-meta">records {records.join(", ")}</span>
            </summary>
            <div className="fold-body">
              {tools.map((t) => (
                <code key={String(t)} className="tool-chip">
                  {String(t)}
                </code>
              ))}
              <p className="quiet">No tool can write. Tools read records and file a proposal.</p>
            </div>
          </details>
        </Row>
      );
    }
    case "model_error":
      return (
        <Row kind="error" tone="bad" time={time} title={`Model error · attempt ${asNumber(p.attempt) ?? "?"}`}>
          <p className="tl-text">{asString(p.error)}</p>
        </Row>
      );
    case "proposal": {
      const cited = run?.proposal?.evidence ?? [];
      return (
        <Row
          kind="proposal"
          time={time}
          title="Proposal submitted"
          meta={
            <>
              <code>{asString(p.decision)}</code> · {asArray(p.evidence_ids).length} quote(s) cited
            </>
          }
        >
          {p.value != null && <p className="tl-text mono">{String(p.value)}</p>}
          <p className="tl-text">{asString(p.rationale)}</p>
          {cited.map((e) => (
            <button
              key={e.id}
              className="tl-quote"
              onClick={() => props.onOpenRecord?.(e.record_id, e.span_start, e.span_start + e.quote.length)}
              title="Open this quote in its source document"
            >
              <span className="quote">{e.quote}</span>
              <span className="tl-meta">
                {e.id} · record {e.record_id}
              </span>
            </button>
          ))}
          <p className="quiet">A proposal changes nothing. The deterministic verifier decides.</p>
        </Row>
      );
    }
    case "terminated":
      return (
        <Row
          kind="end"
          time={time}
          title="Loop ended"
          meta={
            <>
              <code>{asString(p.reason)}</code> · {asNumber(p.steps)} turn(s) · {asNumber(p.tool_calls)} tool call(s) ·{" "}
              {asNumber(p.invalid_calls)} invalid · {asNumber(p.model_errors)} model error(s)
            </>
          }
        >
          {null}
        </Row>
      );
    case "validation": {
      const checks = asArray(p.checks) as Check[];
      const accepted = p.accepted === true;
      const onlyAbstention = checks.length === 1 && checks[0]?.name === "abstained";
      const failed = checks.filter((c) => !c.passed).length;
      return (
        <Row
          kind="verifier"
          tone={accepted ? "good" : onlyAbstention ? undefined : "bad"}
          time={time}
          title={accepted ? "Verifier accepted" : onlyAbstention ? "Verifier: nothing to verify" : "Verifier declined"}
          meta={
            <>
              {checks.length - failed} of {checks.length} checks passed
              {asString(p.action) ? (
                <>
                  {" "}
                  · action <code>{asString(p.action)}</code>
                </>
              ) : null}
              {asString(p.basis) ? (
                <>
                  {" "}
                  · basis <code>{asString(p.basis)}</code>
                </>
              ) : null}
            </>
          }
        >
          {asString(p.note) && <p className="tl-text">{asString(p.note)}</p>}
          {checks.length > 0 && <CheckList checks={checks} />}
        </Row>
      );
    }
    case "outcome": {
      const outcome = asString(p.outcome) ?? "?";
      const tone = outcome === "applied" ? "good" : outcome === "abstained" ? "warn" : "bad";
      return (
        <Row kind="outcome" tone={tone} time={time} title={`Outcome: ${outcome}`}>
          {p.applied != null ? (
            <details className="calls-fold">
              <summary>
                <span className="fold-count">Change applied by the pipeline</span>
              </summary>
              <Json value={p.applied} />
            </details>
          ) : (
            <p className="tl-text">Canonical data unchanged.</p>
          )}
        </Row>
      );
    }
    default:
      return (
        <Row kind="other" time={time} title={event.type}>
          <Json value={p} />
        </Row>
      );
  }
}
