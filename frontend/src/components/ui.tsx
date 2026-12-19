// Small presentational pieces shared by every screen.
import { ReactNode } from "react";

export function Badge({ tone, children, title }: { tone: string; children: ReactNode; title?: string }) {
  return (
    <span className={`badge badge-${tone}`} title={title}>
      {children}
    </span>
  );
}

/** A verdict is shown exactly as the engine stored it. Abstentions stay abstentions. */
export function VerdictBadge({ status }: { status: string }) {
  const tone = status === "RESOLVED" ? "good" : status === "UNRESOLVED" ? "warn" : "muted";
  return <Badge tone={tone}>{status.replace(/_/g, " ")}</Badge>;
}

export function OutcomeBadge({ outcome, status }: { outcome: string | null; status: string }) {
  if (status === "running") return <Badge tone="live">running</Badge>;
  const tone =
    outcome === "applied" ? "good" : outcome === "rejected" ? "bad" : outcome === "failed" ? "bad" : "muted";
  return <Badge tone={tone}>{outcome ?? "no outcome"}</Badge>;
}

/** Scripted runs are tests of the harness and verifier. They are never a model result. */
export function ScriptedBadge() {
  return (
    <span className="scripted-chip" title="Produced by a scripted test adapter. No language model was called.">
      SCRIPTED — not AI
    </span>
  );
}

export function ErrorNote({ message }: { message: string }) {
  return <p className="error-note">Could not load: {message}</p>;
}

/** Who produced a run. A scripted adapter is never shown as a model. */
export function RunSource({ run }: { run: { scripted: boolean; model: string | null; adapter: string } }) {
  return run.scripted ? <ScriptedBadge /> : <code>{run.model ?? run.adapter}</code>;
}

export function Loading() {
  return (
    <div role="status" aria-label="Loading" style={{ maxWidth: 420 }}>
      <div className="skel" style={{ width: "70%" }} />
      <div className="skel" style={{ width: "45%" }} />
    </div>
  );
}

export function Section({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section className="section">
      <header className="section-head">
        <h2>{title}</h2>
        {aside && <div className="section-aside">{aside}</div>}
      </header>
      {children}
    </section>
  );
}

/** Any JSON value, printed as text. Used for tool arguments and results. */
export function Json({ value }: { value: unknown }) {
  return <pre className="json">{JSON.stringify(value, null, 2)}</pre>;
}

export function Metric({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="metric">
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

// ----------------------------------------------------------------- helpers --
export const usd = (v: number | null | undefined, digits = 2) => (v == null ? "—" : `$${v.toFixed(digits)}`);
/** "bank_statement" -> "Bank statement". The stored value, only made readable. */
export const pretty = (key: string) => {
  const s = key.replace(/_/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
};
export const formatInt =(n: number) => n.toLocaleString("en-US");

export function formatDuration(ms: number | null): string {
  if (ms === null) return "—";
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}

export function formatTime(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

export function truncate(text: string, max: number): string {
  return text.length > max ? text.slice(0, max - 1) + "…" : text;
}

/** Narrowing helpers for event payloads, which arrive as loosely typed JSON. */
export const asString = (v: unknown): string | null => (typeof v === "string" ? v : null);
export const asNumber = (v: unknown): number | null => (typeof v === "number" ? v : null);
export const asRecord = (v: unknown): Record<string, unknown> | null =>
  v !== null && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : null;
export const asArray = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
