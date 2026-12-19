"""Clustering: turn pairwise matches into entities, without chaining errors.

Naive approach: "if A matches B and B matches C, they are all one entity"
(transitive closure). That fuses unrelated companies through one bad link.

What we do instead:
  1. Union-find (disjoint sets), the standard structure for merging groups.
  2. Process match edges strongest-first, so the best evidence decides first.
  3. A cannot-link rule: a cluster may contain at most ONE distinct tax id.
     A union that would break the rule is refused and reported.
"""
from __future__ import annotations

from typing import Iterable, Optional


class ConstrainedUnionFind:
    def __init__(self, tax_id_of: dict[int, Optional[str]]):
        self.parent = {record_id: record_id for record_id in tax_id_of}
        # root -> set of distinct tax ids present in that cluster
        self.tax_ids = {r: ({t} if t else set()) for r, t in tax_id_of.items()}

    def find(self, x: int) -> int:
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:            # path compression
            self.parent[x], x = root, self.parent[x]
        return root

    def union(self, a: int, b: int) -> bool:
        """Merge the clusters of a and b. Returns False if the merge is refused."""
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return True
        if len(self.tax_ids[ra] | self.tax_ids[rb]) > 1:
            return False                         # would mix two different tax ids
        if ra > rb:                              # smallest id becomes the root:
            ra, rb = rb, ra                      # deterministic cluster labels
        self.parent[rb] = ra
        self.tax_ids[ra] |= self.tax_ids.pop(rb)
        return True


def cluster(
    tax_id_of: dict[int, Optional[str]],
    match_edges: Iterable[tuple[int, int, float]],
) -> tuple[dict[int, int], list[tuple[int, int]]]:
    """Group records into entities.

    tax_id_of:   every record id -> its tax id (or None)
    match_edges: (record_a, record_b, score) for pairs judged to be a match

    Returns (record_id -> cluster label, refused edges). The cluster label is
    the smallest record id in the cluster.
    """
    uf = ConstrainedUnionFind(tax_id_of)
    refused: list[tuple[int, int]] = []
    # strongest first; ties broken by ids so the result never depends on input order
    for a, b, _score in sorted(match_edges, key=lambda e: (-e[2], e[0], e[1])):
        if not uf.union(a, b):
            refused.append((a, b))
    return {record_id: uf.find(record_id) for record_id in tax_id_of}, refused
