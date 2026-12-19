// Entity names for labels. Loaded once from GET /entities.
import { EntitySummary } from "./api";

export const NAME_LIST_LIMIT = 500; // the API's maximum page size

export interface EntityNames {
  byId: Map<number, string | null>;
  complete: boolean; // false when there are more entities than one page holds
}

export function toNames(entities: EntitySummary[] | null): EntityNames {
  const list = entities ?? [];
  return {
    byId: new Map(list.map((e) => [e.id, e.canonical_name])),
    complete: entities !== null && list.length < NAME_LIST_LIMIT,
  };
}

/** "NAME (entity 7)". An id missing from a complete list no longer exists:
 *  usually it was merged into another entity after the run. We say so instead
 *  of guessing a name. */
export function entityLabel(names: EntityNames, id: number): string {
  if (names.byId.has(id)) return `${names.byId.get(id) ?? "unnamed"} (entity ${id})`;
  return names.complete ? `entity ${id} (no longer exists)` : `entity ${id}`;
}

export const entityExists = (names: EntityNames, id: number) => !names.complete || names.byId.has(id);
