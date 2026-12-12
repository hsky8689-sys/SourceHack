"""The call graph (step 12 of docs/pipeline-sequence.md): language-agnostic, built from any adapter's output.

One graph holds the project and the library code. `project` mode is a filtered view of it, not a copy.
Every walk keeps a visited set, so recursive cycles (A -> A, A -> B -> A) are visited once.
"""
from __future__ import annotations

from collections import deque
from typing import Literal

import networkx as nx

from sourcehack2026.models import CallSite, Edge, Symbol

_RANK = {"resolved": 0, "heuristic": 1, "unresolved": 2}


def build_graph(symbols: list[Symbol], call_sites: list[CallSite], edges: list[Edge]) -> nx.DiGraph:
    """Nodes are Symbol ids. Calls from A to B share one graph edge listing each call site.

    An unresolved call gets a dead-end node "?<call site id>" (kind "unresolved"), so the UI shows
    where the parsed code ends instead of a guess.
    """
    graph = nx.DiGraph()
    for s in symbols:
        graph.add_node(s.id, name=s.name, kind=s.kind, origin=s.origin, package=s.package,
                       file=s.location.file, line=s.location.start_line, recursive=False)
    sites = {c.id: c for c in call_sites}
    for e in edges:
        target = e.callee_id
        if target is None:
            target = f"?{e.call_site_id}"
            site = sites.get(e.call_site_id)
            graph.add_node(target, name=site.callee_text if site else "?", kind="unresolved",
                           origin="unknown", recursive=False)
        call = {"call_site_id": e.call_site_id, "resolution": e.resolution, "reason": e.reason}
        if graph.has_edge(e.caller_id, target):
            data = graph.edges[e.caller_id, target]
            data["calls"].append(call)
            if _RANK[e.resolution] < _RANK[data["resolution"]]:
                data["resolution"] = e.resolution  # the edge is as good as its best call
        else:
            graph.add_edge(e.caller_id, target, resolution=e.resolution, calls=[call])
    for node in recursive(graph):
        graph.nodes[node]["recursive"] = True
    return graph


def recursive(graph: nx.DiGraph) -> set[str]:
    """Functions on a call cycle: strongly connected components (Tarjan, O(V + E)) plus self-calls.

    "Recursive", never "infinite": whether the recursion stops can't be decided without running it.
    """
    found: set[str] = set()
    for component in nx.strongly_connected_components(graph):
        if len(component) > 1:
            found |= component
        else:
            node = next(iter(component))
            if graph.has_edge(node, node):
                found.add(node)
    return found


def view(graph: nx.DiGraph, mode: Literal["project", "framework"]) -> nx.DiGraph:
    """framework: everything. project: without library code (dead ends stay, they mark the boundary)."""
    if mode == "framework":
        return graph
    return nx.subgraph_view(graph, filter_node=lambda n: graph.nodes[n].get("origin") != "library")


def neighborhood(graph: nx.DiGraph, symbol_id: str, depth: int) -> nx.DiGraph:
    """symbol_id with its callers and callees up to `depth` calls away: a BFS that stops at depth."""
    if symbol_id not in graph:
        return nx.DiGraph()
    down = nx.single_source_shortest_path_length(graph, symbol_id, cutoff=depth)
    up = nx.single_source_shortest_path_length(graph.reverse(copy=False), symbol_id, cutoff=depth)
    return graph.subgraph(set(down) | set(up))


def chain_to_entry(graph: nx.DiGraph, symbol_id: str, entry_points: dict[str, str]) -> list[str] | None:
    """The shortest chain from an entry point down to symbol_id, or None when none reaches it.

    Searches callers backward from symbol_id, so it only touches that symbol's ancestors, not the
    whole graph. Breadth-first, so the first entry point found is the nearest one.
    """
    if symbol_id not in graph:
        return None
    toward_symbol: dict[str, str | None] = {symbol_id: None}
    queue = deque([symbol_id])
    while queue:
        node = queue.popleft()
        if node in entry_points:
            chain: list[str] = []
            current: str | None = node
            while current is not None:
                chain.append(current)
                current = toward_symbol[current]
            return chain
        for caller in graph.predecessors(node):
            if caller not in toward_symbol:
                toward_symbol[caller] = node
                queue.append(caller)
    return None
