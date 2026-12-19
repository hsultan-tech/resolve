// The application shell: top bar, a tiny hash router, and the disclosure bar.
//
// Routes (the part of the URL after '#'):
//   /story                 the guided investigation (its own full-screen shell); also /demo
//   /workspace             the engineering console (graph, timeline, verifier, inspector)
//   /investigations        queue and past runs
//   /investigations/:id    one run with its full execution trace
//   /entities              search and list
//   /entities/:id          facts, claims, source text, evidence graph
//   /evidence              add one new document
//   /measured              evaluation: rules alone vs selective investigation
import { useState } from "react";
import { api, Availability, Stats } from "./api";
import { AddEvidencePage } from "./components/AddEvidence";
import { MeasuredPage } from "./components/MeasuredPage";
import { EntitiesPage } from "./components/EntitiesPage";
import { EntityDetail } from "./components/EntityDetail";
import { InvestigationDetail } from "./components/InvestigationDetail";
import { InvestigationsPage } from "./components/InvestigationsPage";
import { Story } from "./components/Story";
import { formatInt, ScriptedBadge } from "./components/ui";
import { Workspace } from "./components/Workspace";
import { useHashRoute, useLoad } from "./hooks";
import { EntityNames, NAME_LIST_LIMIT, toNames } from "./names";

const NAV: [string, string][] = [
  ["/workspace", "Console"],
  ["/investigations", "Investigations"],
  ["/entities", "Entities"],
  ["/evidence", "Evidence"],
  ["/measured", "Evaluation"],
];

export function App() {
  const route = useHashRoute();
  const [tick, setTick] = useState(0);
  // Counts and names are reloaded on every navigation and whenever the
  // workspace changes something: an applied investigation can merge two entities.
  const stats = useLoad(api.stats, [route, tick]);
  const availability = useLoad(api.availability, [route, tick]);
  const entities = useLoad(() => api.entities(undefined, NAME_LIST_LIMIT), [route, tick]);
  const names = toNames(entities.data);
  const section = route === "/demo" || route === "/" ? "story" : route.split("/")[1];
  const fill = section === "workspace";

  // The guided investigation has its own shell; everything else is the engineering console.
  if (section === "story") return <Story onChanged={() => setTick((t) => t + 1)} />;

  return (
    <div className="app">
      <header className="topbar">
        <a className="brand" href="#/story" aria-label="Resolve, guided investigation">
          <BrandMark />
          Resolve
        </a>
        <nav className="topnav" aria-label="Sections">
          <a href="#/story" className="topnav-guided">
            Guided view
          </a>
          {NAV.map(([path, label]) => (
            <a key={path} href={`#${path}`} className={`/${section}` === path ? "current" : ""} aria-current={`/${section}` === path ? "page" : undefined}>
              {label}
            </a>
          ))}
        </nav>
        <StatusStrip stats={stats.data} error={stats.error} availability={availability.data} />
      </header>

      <main className={fill ? "fill" : "page"}>
        {fill ? (
          <Workspace names={names} onChanged={() => setTick((t) => t + 1)} />
        ) : (
          <div className="page-inner">
            <Page route={route} names={names} />
          </div>
        )}
      </main>

      <footer className="footbar">
        <strong>Synthetic data</strong>
        <span className="grow">
          Every business, document and figure was generated or hand-written for testing. Values on screen are read from the running API; nothing is
          mocked.
        </span>
      </footer>
    </div>
  );
}

function Page({ route, names }: { route: string; names: EntityNames }) {
  const [, section, idText] = route.split("/");
  const id = idText ? Number(idText) : null;
  if (id !== null && !Number.isInteger(id)) return <p className="error-note">Not a valid id: {idText}</p>;

  if (section === "investigations") {
    return id === null ? <InvestigationsPage names={names} /> : <InvestigationDetail key={id} id={id} names={names} />;
  }
  if (section === "entities") {
    return id === null ? <EntitiesPage /> : <EntityDetail key={id} id={id} />;
  }
  if (section === "evidence") return <AddEvidencePage names={names} />;
  if (section === "measured") return <MeasuredPage />;
  return <p className="error-note">No such page: {route}</p>;
}

function StatusStrip({ stats, error, availability }: { stats: Stats | null; error: string | null; availability: Availability | null }) {
  if (error) {
    return (
      <div className="topbar-right" role="status">
        <i className="dot dot-bad" /> API unreachable: {error}
      </div>
    );
  }
  if (!stats) return <div className="topbar-right">connecting…</div>;
  const status = stats.reconciliations_by_status;
  return (
    <div className="topbar-right">
      <span className="stat">
        <b>{formatInt(stats.records)}</b> records
      </span>
      <span className="stat">
        <b>{formatInt(stats.entities)}</b> entities
      </span>
      <span className="stat" title="Facts with a published value">
        <i className="dot dot-ok" /> <b>{formatInt(status.RESOLVED ?? 0)}</b> resolved
      </span>
      <span className="stat" title="Sources disagree and no rule decides: no value is published">
        <i className="dot dot-warn" /> <b>{formatInt(status.UNRESOLVED ?? 0)}</b> unresolved
      </span>
      <span className="stat" title="Too little independent support: no value is published">
        <i className="dot" /> <b>{formatInt(status.INSUFFICIENT_EVIDENCE ?? 0)}</b> insufficient
      </span>
      <span className="sep" />
      {availability === null ? null : !availability.available ? (
        <span title={availability.reason ?? ""}>
          <i className="dot dot-bad" /> no model configured
        </span>
      ) : availability.scripted ? (
        <ScriptedBadge />
      ) : (
        <span title={`adapter ${availability.adapter}`}>
          <i className="dot dot-live" /> <code>{availability.model}</code>
        </span>
      )}
    </div>
  );
}

/** Two records resolving into one: the product in a mark. */
function BrandMark() {
  return (
    <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
      <path d="M3 4.5h4.2c2.4 0 3.3 4.5 6.3 4.5M3 13.5h4.2c2.4 0 3.3-4.5 6.3-4.5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
      <circle cx="14.2" cy="9" r="2" fill="currentColor" />
    </svg>
  );
}
