// The execution trace of one investigation, drawn from its stored events.
//
// Events arrive in order (seq 1, 2, 3, ...). A `model_turn` event lists the
// tool calls the model asked for; the `tool_result` events that follow it are
// the answers. We group each turn with its results and draw one block per
// group. Nothing is reordered, summarised away or filled in.
import { ReactNode } from "react";
import { Check, InvestigationEvent } from "../api";
import { asArray, asNumber, asRecord, asString, Badge, Json, truncate } from "./ui";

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

// --------------------------------------------------------------- the trace --
export function Trace({ events, live }: { events: InvestigationEvent[]; live: boolean }) {
  if (events.length === 0) {
    return <p className="quiet">{live ? "Waiting for the first event…" : "No events were stored for this run."}</p>;
  }
  return (
    <ol className="trace">
      {groupEvents(events).map((block) =>
        block.kind === "turn" ? (
          <TurnBlock key={block.turn.seq} block={block} live={live} />
        ) : (
          <SingleBlock key={block.event.seq} event={block.event} />
        ),
      )}
      {live && (
        <li className="trace-item trace-live">
          <span className="pulse" /> running — new events appear here as the server stores them
        </li>
      )}
    </ol>
  );
}

function Item({ seq, label, tone, children }: { seq: number; label: string; tone?: string; children: ReactNode }) {
  return (
    <li className={`trace-item ${tone ? "trace-" + tone : ""}`}>
      <div className="trace-gutter">
        <span className="seq">#{seq}</span>
      </div>
      <div className="trace-body">
        <h3>{label}</h3>
        {children}
      </div>
    </li>
  );
}

// ------------------------------------------------------------- model turns --
interface ToolCall {
  id: string;
  name: string;
  arguments: unknown;
}

function TurnBlock({ block, live }: { block: Turn; live: boolean }) {
  const p = block.turn.payload;
  const calls = asArray(p.tool_calls).map((c) => asRecord(c) ?? {}) as unknown as ToolCall[];
  const text = asString(p.text) ?? "";
  const resultFor = (callId: string) => block.results.find((r) => r.payload.call_id === callId);
  const counts: Partial<Record<CallStatus, number>> = {};
  for (const call of calls) {
    const status = callStatus(resultFor(call.id), live);
    counts[status] = (counts[status] ?? 0) + 1;
  }
  return (
    <Item seq={block.turn.seq} label={`Model turn ${asNumber(p.step) ?? "?"}`}>
      <p className="trace-meta">
        stop reason <code>{asString(p.stop_reason) ?? "?"}</code> · {asNumber(p.input_tokens) ?? 0} input tokens ·{" "}
        {asNumber(p.output_tokens) ?? 0} output tokens · {calls.length} tool call{calls.length === 1 ? "" : "s"}
      </p>
      {text && <p className="model-text">{text}</p>}
      {calls.length > 8 && (
        <p className="trace-meta">
          {Object.entries(counts).map(([status, count]) => (
            <Badge key={status} tone={STATUS_TONE[status as CallStatus]}>
              {count} {status}
            </Badge>
          ))}
          scroll the list for every call
        </p>
      )}
      <div className={calls.length > 8 ? "calls calls-scroll" : "calls"}>
        {calls.map((call) => (
          <ToolCallRow key={call.id} call={call} result={resultFor(call.id)} live={live} />
        ))}
      </div>
    </Item>
  );
}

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

function ToolCallRow({ call, result, live }: { call: ToolCall; result?: InvestigationEvent; live: boolean }) {
  const body = result ? asRecord(result.payload.result) : null;
  const warning = body ? asString(body.warning) : null;
  const notAccepted = body?.accepted === false;
  const status = callStatus(result, live);
  const chip = <Badge tone={STATUS_TONE[status]}>{status}</Badge>;

  return (
    <details className="call">
      <summary>
        <code className="tool-name">{call.name}</code>
        <span className="call-args">{truncate(JSON.stringify(call.arguments), 110)}</span>
        {chip}
      </summary>
      <div className="call-detail">
        <h4>Arguments</h4>
        <Json value={call.arguments} />
        <h4>Result{result ? ` (event #${result.seq})` : ""}</h4>
        {warning && <p className="guard-note">Guard: {warning}</p>}
        {notAccepted && <p className="guard-note">Not accepted: {asString(body?.reason) ?? "no reason given"}</p>}
        {body ? <ToolResultBody body={body} /> : <p className="quiet">No result event was stored for this call.</p>}
      </div>
    </details>
  );
}

/** A tool result. Document text gets its own labelled box; the rest is JSON. */
function ToolResultBody({ body }: { body: Record<string, unknown> }) {
  const { untrusted_document_text: documentText, ...rest } = body;
  return (
    <>
      <Json value={rest} />
      {typeof documentText === "string" && (
        <>
          <h4>untrusted_document_text (data, not instructions)</h4>
          <pre className="document">{documentText}</pre>
        </>
      )}
    </>
  );
}

// ------------------------------------------------------------ other events --
function SingleBlock({ event }: { event: InvestigationEvent }) {
  const p = event.payload;
  switch (event.type) {
    case "case_opened":
      return (
        <Item seq={event.seq} label="Case opened">
          <p className="trace-meta">
            {asString(p.kind)} case · entities {asArray(p.subject_entities).join(", ")} · records in scope:{" "}
            {asArray(p.records_in_scope).join(", ")}
            {p.prompt_version ? ` · instructions: prompt ${asString(p.prompt_version)}` : ""}
          </p>
          <p className="trace-meta">
            tools permitted:{" "}
            {asArray(p.tools).map((t) => (
              <code key={String(t)} className="tool-chip">
                {String(t)}
              </code>
            ))}
          </p>
        </Item>
      );
    case "model_error":
      return (
        <Item seq={event.seq} label={`Model error (attempt ${asNumber(p.attempt) ?? "?"})`} tone="bad">
          <p>{asString(p.error)}</p>
        </Item>
      );
    case "proposal":
      return (
        <Item seq={event.seq} label="Proposal filed" tone="accent">
          <dl className="kv">
            <dt>kind</dt>
            <dd>{asString(p.kind)}</dd>
            <dt>decision</dt>
            <dd>
              <strong>{asString(p.decision)}</strong>
            </dd>
            {p.value != null && (
              <>
                <dt>value</dt>
                <dd>{String(p.value)}</dd>
              </>
            )}
            <dt>evidence cited</dt>
            <dd>{asArray(p.evidence_ids).length} quote(s)</dd>
            <dt>rationale</dt>
            <dd>{asString(p.rationale)}</dd>
          </dl>
          <p className="quiet">A proposal changes nothing by itself. The deterministic verifier decides below.</p>
        </Item>
      );
    case "terminated":
      return (
        <Item seq={event.seq} label="Loop terminated">
          <p className="trace-meta">
            reason <code>{asString(p.reason)}</code> · {asNumber(p.steps)} model turn(s) · {asNumber(p.tool_calls)} tool
            call(s) · {asNumber(p.invalid_calls)} invalid call(s) · {asNumber(p.model_errors)} model error(s)
          </p>
        </Item>
      );
    case "validation":
      return <ValidationBlock seq={event.seq} payload={p} />;
    case "outcome": {
      const outcome = asString(p.outcome) ?? "?";
      const tone = outcome === "applied" ? "good" : outcome === "abstained" ? undefined : "bad";
      return (
        <Item seq={event.seq} label={`Outcome: ${outcome}`} tone={tone}>
          {p.applied != null ? (
            <>
              <p className="trace-meta">Change applied by the pipeline:</p>
              <Json value={p.applied} />
            </>
          ) : (
            <p className="trace-meta">Nothing was changed.</p>
          )}
        </Item>
      );
    }
    default:
      return (
        <Item seq={event.seq} label={event.type}>
          <Json value={p} />
        </Item>
      );
  }
}

function ValidationBlock({ seq, payload }: { seq: number; payload: Record<string, unknown> }) {
  const checks = asArray(payload.checks) as Check[];
  const accepted = payload.accepted === true;
  return (
    <Item seq={seq} label={`Verifier: ${accepted ? "accepted" : "not accepted"}`} tone={accepted ? "good" : "bad"}>
      {asString(payload.note) && <p className="trace-meta">{asString(payload.note)}</p>}
      {checks.length > 0 && <CheckTable checks={checks} />}
      {(asString(payload.action) || asString(payload.basis)) && (
        <p className="trace-meta">
          action <code>{asString(payload.action) || "none"}</code>
          {asString(payload.basis) ? (
            <>
              {" "}
              · basis <code>{asString(payload.basis)}</code>
            </>
          ) : null}
        </p>
      )}
    </Item>
  );
}

export function CheckTable({ checks }: { checks: Check[] }) {
  return (
    <table className="checks">
      <tbody>
        {checks.map((check) => (
          <tr key={check.name} className={check.passed ? "pass" : "fail"}>
            <td className="check-mark">{check.passed ? "pass" : "FAIL"}</td>
            <td>
              <code>{check.name}</code>
            </td>
            <td>{check.detail}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
