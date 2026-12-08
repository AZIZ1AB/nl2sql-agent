"""Join graph over (declared + inferred) relationships.

Retrieval returns the tables a question *mentions*; the join graph adds the
*bridge* tables needed to connect them (approximate Steiner tree via repeated
multi-source Dijkstra) and hands the LLM explicit ON-conditions, which is the
single biggest accuracy lever for multi-join queries on unfamiliar schemas.
"""
from __future__ import annotations

import heapq
from dataclasses import dataclass

from ..schema.model import Relationship


@dataclass
class JoinPlan:
    tables: list[str]               # requested + bridge tables, lower-case fqns
    bridges: list[str]
    edges: list[Relationship]
    disconnected: list[str]


class JoinGraph:
    def __init__(self, relationships: list[Relationship], min_confidence: float = 0.5):
        self.adj: dict[str, list[tuple[str, float, Relationship]]] = {}
        for r in relationships:
            if r.confidence < min_confidence:
                continue
            a, b = r.src_table.lower(), r.dst_table.lower()
            w = 1.0 + 2.0 * (1.0 - r.confidence)    # prefer confident, short paths
            self.adj.setdefault(a, []).append((b, w, r))
            self.adj.setdefault(b, []).append((a, w, r))

    def path_from(self, sources: set[str], target: str, max_hops: int = 4) -> list[Relationship] | None:
        dist = {s: 0.0 for s in sources}
        prev: dict[str, tuple[str, Relationship]] = {}
        hops = {s: 0 for s in sources}
        heap = [(0.0, s) for s in sources]
        heapq.heapify(heap)
        while heap:
            d, node = heapq.heappop(heap)
            if node == target:
                path = []
                while node not in sources:
                    node, rel = prev[node][0], prev[node][1]
                    path.append(rel)
                return path[::-1]
            if d > dist.get(node, float("inf")) or hops[node] >= max_hops:
                continue
            for nxt, w, rel in self.adj.get(node, []):
                nd = d + w
                if nd < dist.get(nxt, float("inf")):
                    dist[nxt], prev[nxt], hops[nxt] = nd, (node, rel), hops[node] + 1
                    heapq.heappush(heap, (nd, nxt))
        return None

    def connect(self, tables: list[str], max_hops: int = 4) -> JoinPlan:
        """`tables` ordered by relevance; returns a connected join plan."""
        tables = [t.lower() for t in tables]
        if not tables:
            return JoinPlan([], [], [], [])
        tree = {tables[0]}
        edges: list[Relationship] = []
        disconnected: list[str] = []
        for t in tables[1:]:
            if t in tree:
                continue
            path = self.path_from(tree, t, max_hops)
            if path is None:
                disconnected.append(t)
                continue
            for rel in path:
                tree.update({rel.src_table.lower(), rel.dst_table.lower()})
                if rel not in edges:
                    edges.append(rel)
        # Include direct edges among selected tables that the tree didn't need (alternate paths).
        for a in tree:
            for b, _, rel in self.adj.get(a, []):
                if b in tree and rel not in edges:
                    edges.append(rel)
        bridges = [t for t in tree if t not in tables]
        ordered = [t for t in tables if t in tree or t in disconnected] + bridges
        return JoinPlan(ordered, bridges, edges, disconnected)
