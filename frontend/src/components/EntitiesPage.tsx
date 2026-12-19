// Entities: search and list.
import { useState } from "react";
import { api } from "../api";
import { useLoad } from "../hooks";
import { Badge, ErrorNote, Loading, Section } from "./ui";

export function EntitiesPage() {
  const [typed, setTyped] = useState("");
  const [q, setQ] = useState("");
  const entities = useLoad(() => api.entities(q || undefined, 200), [q]);

  return (
    <>
      <h1>Entities</h1>
      <p className="lede">
        An entity is a group of source records the engine decided describe the same business. Open one to see its
        facts, the claims behind each fact, and the quoted evidence.
      </p>
      <form
        className="search"
        onSubmit={(event) => {
          event.preventDefault();
          setQ(typed.trim());
        }}
      >
        <input
          value={typed}
          onChange={(event) => setTyped(event.target.value)}
          placeholder="Search by name…"
          aria-label="Search entities by name"
        />
        <button type="submit">Search</button>
        {q && (
          <button
            type="button"
            onClick={() => {
              setTyped("");
              setQ("");
            }}
          >
            Clear
          </button>
        )}
      </form>

      <Section title={q ? `Entities matching "${q}"` : "All entities"}>
        {entities.error && <ErrorNote message={entities.error} />}
        {entities.loading && !entities.data && <Loading />}
        {entities.data && entities.data.length === 0 && <p className="quiet">No entity matches.</p>}
        {entities.data && entities.data.length > 0 && (
          <>
            <table className="grid">
              <thead>
                <tr>
                  <th>Id</th>
                  <th>Canonical name</th>
                  <th className="num">Records</th>
                  <th>Unresolved facts</th>
                </tr>
              </thead>
              <tbody>
                {entities.data.map((entity) => (
                  <tr key={entity.id}>
                    <td>{entity.id}</td>
                    <td>
                      <a href={`#/entities/${entity.id}`}>{entity.canonical_name ?? "(no name extracted)"}</a>
                    </td>
                    <td className="num">{entity.record_count}</td>
                    <td>
                      {entity.unresolved_count > 0 ? (
                        <Badge tone="warn">{entity.unresolved_count} unresolved</Badge>
                      ) : (
                        <span className="quiet">none</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {entities.data.length === 200 && <p className="quiet">Showing the first 200. Search to narrow the list.</p>}
          </>
        )}
      </Section>
    </>
  );
}
