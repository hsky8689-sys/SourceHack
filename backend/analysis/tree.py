"""Call trees for the page: each function with what it calls underneath, in source order.

- The roots are the project's functions in Program.cs (decided 2026-12-12: start there).
- Project functions are expanded; library functions are leaves (their code shows in level 5 docs).
- A call the analysis couldn't follow is shown only if the walk would stop there (analysis/csharp/unknowns.py):
  a resolver gap or an unexpanded package. Plain .NET calls are only counted.
- Each function is expanded once per response. Later appearances say "seen", calls back up the
  branch say "recursive", and functions at the depth or size limit say "more" (ask for them as a root).

Plain Python: no Django, no network.
"""
from __future__ import annotations

from pathlib import PurePosixPath

import networkx as nx

from analysis.explore import StopRule, children, continues_chain, is_dead_end
from sourcehack2026.models import Symbol

FUNCTION_KINDS = {"method", "constructor", "function", "lambda"}
MAX_NODES = 400


def program_functions(symbols: list[Symbol], entry_points: dict[str, str] | None = None) -> list[str]:
    """The project's functions declared in any Program.cs, by file and line.

    A repo without Program.cs (no C#) starts at its `main` functions instead (analysis/generic.py).
    """
    found = [s for s in symbols if s.origin == "project" and s.kind in FUNCTION_KINDS
             and PurePosixPath(s.location.file).name.lower() == "program.cs"]
    if not found and entry_points:
        found = [s for s in symbols if entry_points.get(s.id) == "main"]
    return [s.id for s in sorted(found, key=lambda s: (s.location.file, s.location.start_line))]


class TreeBuilder:
    def __init__(self, graph: nx.DiGraph, symbols: dict[str, Symbol], is_stop: StopRule, depth: int):
        self.graph, self.symbols, self.is_stop, self.depth = graph, symbols, is_stop, depth
        self.expanded: set[str] = set()
        self.count = 0

    def tree(self, root: str) -> dict:
        return self._function(root, ancestors=(), depth=0)

    def _function(self, node_id: str, ancestors: tuple[str, ...], depth: int) -> dict:
        self.count += 1
        node = function_json(self.symbols[node_id], self.symbols)
        if node["origin"] == "library":
            return {**node, "state": "library"}
        if node_id in ancestors:
            return {**node, "state": "recursive"}
        if node_id in self.expanded:
            return {**node, "state": "seen"}
        callees = children(self.graph, node_id)
        if not callees:
            return {**node, "state": "leaf", "children": [], "low_level_calls": 0}
        if depth >= self.depth or self.count >= MAX_NODES:
            return {**node, "state": "more"}
        self.expanded.add(node_id)
        shown, low_level = [], 0
        for callee in callees:
            if is_dead_end(self.graph, callee):
                unknown = self._unknown(node_id, callee)
                if unknown is None:
                    low_level += 1
                elif shown and _continues(shown[-1], unknown):
                    # A.B().C().D(): one row for the whole chain, with the reason its first call gave
                    shown[-1] = {**unknown, "reason": shown[-1]["reason"], "id": shown[-1]["id"]}
                else:
                    shown.append(unknown)
            elif callee in self.symbols:
                shown.append(self._function(callee, (*ancestors, node_id), depth + 1))
        return {**node, "state": "expanded", "children": shown, "low_level_calls": low_level}

    def _unknown(self, caller: str, dead_end: str) -> dict | None:
        data, edge = self.graph.nodes[dead_end], self.graph.edges[caller, dead_end]
        unknown = self.is_stop(dead_end, data, edge)
        if unknown is None:
            return None
        self.count += 1
        file, line, _ = dead_end[1:].rsplit("#", 1)[0].rsplit(":", 2)
        return {"id": dead_end, "kind": "unknown", "name": data.get("name"), "file": file, "line": int(line),
                "reason": edge["calls"][0]["reason"], "gap": unknown.kind, "points_into": list(unknown.points_into),
                "state": "unknown"}


def _continues(previous: dict, unknown: dict) -> bool:
    """`unknown` is the next call in a chain that starts with `previous`, on the same line."""
    return (previous.get("kind") == "unknown" and previous["line"] == unknown["line"]
            and continues_chain(previous["name"] or "", unknown["name"] or ""))


def function_json(symbol: Symbol, symbols: dict[str, Symbol]) -> dict:
    owner = symbols.get(symbol.container_id or "")
    name = "top-level statements" if symbol.name in ("<Main>$", "<module>") else symbol.name
    return {
        "id": symbol.id,
        "kind": symbol.kind,
        "name": name,
        "owner": owner.name if owner else None,
        "language": symbol.language,
        # C# writes "string name"; the generic tier keeps an untyped parameter's type empty
        "parameters": [f"{type_} {param}".strip() for param, type_ in symbol.parameters.items() if param != "<receiver>"],
        "signature": symbol.signature,
        "file": symbol.location.file,
        "line": symbol.location.start_line,
        "origin": symbol.origin,
        "package": symbol.package,
    }


def project_files(symbols: list[Symbol], entry_points: dict[str, str]) -> list[dict]:
    """The project's files that declare functions, by path, each with its functions in line order.

    For the page's file tree, where any function can become the root of the graph: most code hangs under
    controllers and other entry points the framework calls by reflection, so Program.cs's tree misses it.
    `entry` names the kind of entry point a function is ("controller", "main", ...), or is None.
    `line` and `end_line` are where the function starts and ends, for showing its code.
    """
    by_id = {s.id: s for s in symbols}
    files: dict[str, list[Symbol]] = {}
    for s in symbols:
        if s.origin == "project" and s.kind in FUNCTION_KINDS:
            files.setdefault(s.location.file, []).append(s)
    return [{"path": path,
             "functions": [{**function_json(s, by_id), "end_line": s.location.end_line, "entry": entry_points.get(s.id)}
                           for s in sorted(found, key=lambda s: (s.location.start_line, s.id))]}
            for path, found in sorted(files.items(), key=lambda item: item[0].lower())]
