"""The "next unknown" walk: from a path the user is looking at, find the next place below it where the
parsed code stops knowing what happens. It walks the graph only: no network, no LLM.

Language-agnostic: the adapter decides which unresolved calls are worth stopping at (`is_stop`).

Where the walk starts, given the path [p0, ..., pk] the client sends (decided 2026-12-12):
1. every node on the path is resolved: below the last node, pk;
2. the path ends at an unresolved call (a dead end, "?<call site>"): right after it. Nothing is known
   below a dead end, so the walk goes on from its caller, past it: its siblings first, then deeper;
3. the user selected a node on the path: below that node. If the path ends at an unresolved call under
   it, the walk goes on past that call, so earlier stops aren't shown again.

Breadth-first, closest first, then in source order. The order never changes for one analysis, so the
last stop shown is the only cursor needed and the API stays stateless.
The walk never goes from one origin into another (project code into library code): library code is
the "low level" where it ends. Started inside a library, it stays inside that package.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

import networkx as nx

# (dead end id, its node data, the data of the edge into it) -> why to stop there, or None/False
StopRule = Callable[[str, dict, dict], object]


class PathError(ValueError):
    """The path doesn't belong to this graph: unknown node, or two neighbours that aren't caller and callee."""


@dataclass
class Walk:
    root: str                 # where the walk started
    path: list[str]           # the client's path up to the root, then on to the stop
    stop: str | None          # the dead end found, or None when nothing worth stopping at is left
    continued_after: str | None  # the stop the walk went past (rule 2 or 3), if any


def is_dead_end(graph: nx.DiGraph, node: str) -> bool:
    return graph.nodes[node].get("kind") == "unresolved"


def check_path(graph: nx.DiGraph, path: list[str]) -> None:
    if not path:
        raise PathError("the path is empty")
    for node in path:
        if node not in graph:
            raise PathError(f"{node!r} is not in this analysis")
    for caller, callee in zip(path, path[1:]):
        if not graph.has_edge(caller, callee):
            raise PathError(f"{caller!r} doesn't call {callee!r}")


def walk(graph: nx.DiGraph, path: list[str], is_stop: StopRule, selected: str | None = None) -> Walk:
    check_path(graph, path)
    cursor = path[-1] if is_dead_end(graph, path[-1]) else None
    if selected is not None:
        if selected not in path:
            raise PathError(f"the selected node {selected!r} is not on the path")
        index = path.index(selected)
        if is_dead_end(graph, selected):
            cursor = selected
        prefix = path[:index + 1]  # a dead end at the end of the path stays the cursor: it is under `selected`
    else:
        prefix = path
    if cursor is not None and prefix[-1] == cursor:  # rule 2, or a selected dead end: go on from its caller
        prefix = prefix[:-1] or [next(iter(graph.predecessors(cursor)))]
    root = prefix[-1]
    found = _next_stop(graph, root, cursor, is_stop)
    if found is None and cursor is not None and not _reaches(graph, root, cursor):
        found = _next_stop(graph, root, None, is_stop)  # the cursor isn't under this root: start over
    return Walk(root=root, path=prefix + (found[1:] if found else []), stop=found[-1] if found else None,
                continued_after=cursor)


def continues_chain(previous: str, name: str) -> bool:
    """`name` is a later call in a chain that starts with the call `previous`: A.B() then A.B().C()."""
    return name.startswith(f"{previous}(") and ")." in name


def children(graph: nx.DiGraph, node: str) -> list[str]:
    """Callees in source order: by the position of their first call site ("file:line:col")."""
    def first_call(callee: str) -> tuple:
        return min(_position(c["call_site_id"]) for c in graph.edges[node, callee]["calls"])
    return sorted(graph.successors(node), key=first_call)


def _position(call_site_id: str) -> tuple[str, int, int]:
    file, line, column = call_site_id.rsplit("#", 1)[0].rsplit(":", 2)
    return file, int(line), int(column)


def _same_side(graph: nx.DiGraph, root: str) -> Callable[[str], bool]:
    """Nodes the walk may go through: dead ends, and code of the root's own origin (and package)."""
    origin, package = graph.nodes[root].get("origin"), graph.nodes[root].get("package")
    return lambda n: is_dead_end(graph, n) or (
        graph.nodes[n].get("origin") == origin and graph.nodes[n].get("package") == package)


def _bfs(graph: nx.DiGraph, root: str):
    """(node, its parent) in breadth-first order; each node once, so cycles end."""
    allowed = _same_side(graph, root)
    parent: dict[str, str | None] = {root: None}
    queue = deque([root])
    while queue:
        node = queue.popleft()
        yield node, parent
        if is_dead_end(graph, node):
            continue
        for child in children(graph, node):
            if child not in parent and allowed(child):
                parent[child] = node
                queue.append(child)


def _next_stop(graph: nx.DiGraph, root: str, cursor: str | None, is_stop: StopRule) -> list[str] | None:
    passed = cursor is None
    for node, parent in _bfs(graph, root):
        if node == cursor:
            passed = True
        elif passed and is_dead_end(graph, node) and is_stop(node, graph.nodes[node], graph.edges[parent[node], node]):
            chain = [node]
            while parent[chain[-1]] is not None:
                chain.append(parent[chain[-1]])
            return chain[::-1]
    return None


def _reaches(graph: nx.DiGraph, root: str, node: str) -> bool:
    return any(n == node for n, _ in _bfs(graph, root))
