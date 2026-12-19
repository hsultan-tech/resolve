// The application shell: navigation, a tiny hash router, and the footer.
//
// Routes (the part of the URL after '#'):
//   /investigations        queue and past runs
//   /investigations/:id    one run with its execution trace
//   /entities              search and list
//   /entities/:id          facts, claims, source text, evidence graph
//   /evidence              add one new document
//   /measured              measured results: rules alone vs selective investigation
//   /demo                  guide for the recorded demonstration
import { api, Stats } from "./api";
import { AddEvidencePage } from "./components/AddEvidence";
import { DemoGuide } from "./components/DemoGuide";
import { MeasuredPage } from "./components/MeasuredPage";
import { EntitiesPage } from "./components/EntitiesPage";
import { EntityDetail } from "./components/EntityDetail";
import { InvestigationDetail } from "./components/InvestigationDetail";
import { InvestigationsPage } from "./components/InvestigationsPage";
import { formatInt } from "./components/ui";
import { useHashRoute, useLoad } from "./hooks";
import { EntityNames, NAME_LIST_LIMIT, toNames } from "./names";

export function App() {
  const route = useHashRoute();
  // Counts and names are reloaded on every navigation: an applied
  // investigation can merge two entities or resolve a fact.
  const stats = useLoad(api.stats, [route]);
  const entities = useLoad(() => api.entities(undefined, NAME_LIST_LIMIT), [route]);
  const names = toNames(entities.data);

  return (
    <div className="app">
      <header className="masthead">
        <a className="brand" href="#/investigations">
          Resolve
        </a>
        <nav>
          <a href="#/investigations" className={route.startsWith("/investigations") ? "current" : ""}>
            Investigations
          </a>
          <a href="#/entities" className={route.startsWith("/entities") ? "current" : ""}>
            Entities
          </a>
          <a href="#/evidence" className={route.startsWith("/evidence") ? "current" : ""}>
            Add evidence
          </a>
          <a href="#/measured" className={route.startsWith("/measured") ? "current" : ""}>
            Measured results
          </a>
          <a href="#/demo" className={route.startsWith("/demo") ? "current" : ""}>
            Demo
          </a>
        </nav>
        <StatsStrip stats={stats.data} error={stats.error} />
      </header>

      <main>
        <Page route={route} names={names} />
      </main>

      <footer className="disclosure">
        <strong>All data is synthetic.</strong> Every business, document and figure on this page was generated or
        hand-written for testing. Results are computed by the running API; nothing here is mocked.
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
  if (section === "demo") return <DemoGuide names={names} />;
  return <p className="error-note">No such page: {route}</p>;
}

function StatsStrip({ stats, error }: { stats: Stats | null; error: string | null }) {
  if (error) return <span className="stats stats-error">API unreachable: {error}</span>;
  if (!stats) return <span className="stats">…</span>;
  const status = stats.reconciliations_by_status;
  return (
    <span className="stats">
      {formatInt(stats.records)} records · {formatInt(stats.entities)} entities · {formatInt(stats.claims)} claims ·{" "}
      {formatInt(status.RESOLVED ?? 0)} resolved · {formatInt(status.UNRESOLVED ?? 0)} unresolved ·{" "}
      {formatInt(status.INSUFFICIENT_EVIDENCE ?? 0)} insufficient evidence
    </span>
  );
}
