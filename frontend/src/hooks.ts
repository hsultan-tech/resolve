import { useCallback, useEffect, useRef, useState } from "react";
import { api, Investigation, InvestigationEvent } from "./api";

// ------------------------------------------------------------------ loading --
export interface Loaded<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
  reload: () => void;
}

/** Run `load` when `deps` change. The latest call wins; stale answers are dropped. */
export function useLoad<T>(load: () => Promise<T>, deps: unknown[]): Loaded<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let current = true;
    setLoading(true);
    load().then(
      (value) => {
        if (!current) return;
        setData(value);
        setError(null);
        setLoading(false);
      },
      (failure: unknown) => {
        if (!current) return;
        setError(failure instanceof Error ? failure.message : String(failure));
        setLoading(false);
      },
    );
    return () => {
      current = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, version]);

  const reload = useCallback(() => setVersion((v) => v + 1), []);
  return { data, error, loading, reload };
}

// ------------------------------------------------------------------ routing --
/** The part of the URL after '#', e.g. "/investigations/12". */
export function useHashRoute(): string {
  const read = () => window.location.hash.replace(/^#/, "") || "/story";
  const [route, setRoute] = useState(read);
  useEffect(() => {
    const onChange = () => setRoute(read());
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}

// ------------------------------------------------------- investigation trace --
const POLL_MS = 1000;
// The server ends a run after 180 s (config.INVESTIGATION_TIMEOUT_SECONDS). A run
// that is still "running" well past that was interrupted (for example the API
// was restarted); we stop asking instead of polling forever.
const GIVE_UP_MS = 240_000;

export interface Trace {
  investigation: Investigation | null;
  events: InvestigationEvent[];
  error: string | null;
  polling: boolean; // true while the run is still executing on the server
  stalled: boolean; // true when we stopped polling a run that never completed
}

/**
 * Load one investigation and its stored events.
 *
 * The server commits each event as it happens. While the run's status is
 * "running" we ask again every second for the events after the last sequence
 * number we have (`?after=seq`), so a live run fills in step by step. Once
 * the status is "completed" we fetch the remainder once and stop.
 */
export function useTrace(id: number | null): Trace {
  const [investigation, setInvestigation] = useState<Investigation | null>(null);
  const [events, setEvents] = useState<InvestigationEvent[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [stalled, setStalled] = useState(false);
  const lastSeq = useRef(0);

  useEffect(() => {
    let current = true;
    let timer: number | undefined;
    lastSeq.current = 0;
    setInvestigation(null);
    setEvents([]);
    setError(null);
    setStalled(false);
    if (id === null) return;
    const runId = id;

    async function tick() {
      try {
        // Row first, events second: if the row says "completed", the events
        // fetched after it are guaranteed to include the final ones.
        const row = await api.investigation(runId);
        const fresh = await api.events(runId, lastSeq.current);
        if (!current) return;
        const newer = fresh.filter((e) => e.seq > lastSeq.current);
        const newest = newer[newer.length - 1];
        if (newest) {
          lastSeq.current = newest.seq;
          setEvents((previous) => [...previous, ...newer]);
        }
        setInvestigation(row);
        if (row.status === "running") {
          const age = Date.now() - new Date(row.started_at).getTime();
          if (Number.isFinite(age) && age > GIVE_UP_MS) setStalled(true);
          else timer = window.setTimeout(tick, POLL_MS);
        }
      } catch (failure) {
        if (current) setError(failure instanceof Error ? failure.message : String(failure));
      }
    }
    void tick();
    return () => {
      current = false;
      window.clearTimeout(timer);
    };
  }, [id]);

  return { investigation, events, error, polling: investigation?.status === "running" && !stalled, stalled };
}
