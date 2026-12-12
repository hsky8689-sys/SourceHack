"""The generic tier: a call graph for languages without a deep adapter (CLAUDE.md, "Language adapters").

Extraction reads what the language pack's bundled tags query marks: definitions (functions, methods,
classes) and call references. On top of that, a few syntax facts most grammars spell alike: parameter
lists (names and declared types), argument lists, class bases, and bare names passed as arguments.

Resolution is by name, narrowed by scope. Labels, as in CLAUDE.md:
- resolved: scope or a declared type fixes the target: `self.f()` / `this.f()` in the class that declares f
  (or a parsed base), a parameter declared as a parsed class, `Class.f()`, `Class().f()`, an unqualified call
  to a function in the same file (the same package in Go, the same class in Java).
- heuristic: matched by name only (imports are not read), 1-3 candidates; or a function passed as a value
  (found by scope only: a bare name passed as an argument is usually a variable).
- unresolved: no candidate in the parsed code (a library call), or more than MAX_CANDIDATES.

A language joins VERIFIED only once its fixture passes (analysis/tests/fixtures/rosetta/).
Plain Python: no Django; no network except the pack's one-time parser download.
"""
from __future__ import annotations

import os
import re
import threading
from collections import defaultdict
from dataclasses import dataclass
from functools import cache
from pathlib import PurePosixPath

from tree_sitter import Language, Node, Parser, Query, QueryCursor
from tree_sitter_language_pack import PackConfig, get_tags_query, pack_with_config

from sourcehack2026.models import CallSite, Edge, Extraction, Location, Resolution, Symbol

VERIFIED = frozenset({"python", "javascript", "typescript", "tsx", "java", "go", "php"})
MAX_CANDIDATES = 3  # more possible targets than this and the call is unresolved, not a fan-out
_MAX_TEXT = 200

# The pack downloads its parsers on first use (one bundle, ~23 MB). On Vercel only /tmp is writable.
_CACHE_DIR = os.environ.get("TS_PACK_CACHE_DIR") or ("/tmp/tree-sitter-language-pack" if os.environ.get("VERCEL") else None)

_FUNCTIONS = {"function", "method", "constructor"}
_TYPES = {"class", "interface"}
_PREFER = ["constructor", "method", "function", "class", "interface"]  # a node captured twice keeps the first
_CONSTRUCTORS = {"python": "__init__", "php": "__construct", "javascript": "constructor",
                 "typescript": "constructor", "tsx": "constructor"}  # Java: the class's own name
_SELF = {"python": {"self", "cls"}, "javascript": {"this"}, "typescript": {"this"}, "tsx": {"this"},
         "java": {"this", "super"}, "php": {"$this", "self", "static", "parent"}}
# An unqualified call inside a class may mean this.f(): true in Java; not in Python, JS, PHP or Go.
_IMPLICIT_THIS = {"java", "kotlin", "scala", "cpp", "csharp", "dart", "swift", "ruby"}
# `obj.get()` on an object of unknown type: matching these by name would tie every dict, list and promise
# in the repo to whichever project class happens to declare the same method.
_COMMON_METHODS = {
    "get", "set", "put", "add", "append", "extend", "insert", "remove", "delete", "pop", "push", "shift", "clear",
    "update", "keys", "values", "items", "entries", "has", "contains", "includes", "index", "indexOf", "find",
    "filter", "map", "reduce", "forEach", "join", "split", "replace", "strip", "trim", "format", "lower", "upper",
    "startswith", "endswith", "startsWith", "endsWith", "toString", "equals", "hashCode", "length", "size",
    "then", "catch", "finally", "close", "open", "read", "write", "send", "log", "info", "debug", "warn",
    "warning", "error", "copy", "sort", "count", "next", "apply", "call", "bind", "run", "start", "stop",
    "compareTo", "isEmpty", "stream", "collect", "of", "toList", "json", "Println", "Printf", "Errorf", "Sprintf",
    "text", "blob", "arrayBuffer", "formData", "clone",  # fetch's Response
}
# Called by a framework, by convention: where a walk starts. Matched against the signature, which holds
# Java annotations and Python decorators.
_ENTRY_PATTERNS = [
    (re.compile(r"@(Get|Post|Put|Delete|Patch|Request)Mapping\b"), "controller"),     # Spring
    (re.compile(r"@\w+\.(route|get|post|put|delete|patch|websocket)\("), "route"),  # Flask, FastAPI
]
_NEW_NODES = ("new_expression", "object_creation_expression")
_SEPARATORS = re.compile(r"\s*(\?\.|\.|->|::)\s*")
_INSTANCE = re.compile(r"(?:new\s+)?([A-Za-z_]\w*)\(.*\)", re.DOTALL)  # Greeter() / new Greeter(1)
_BASE_LEAVES = {"identifier", "type_identifier", "name"}
# Imports, read from the text: which module a file's bare names come from. Stored in Extraction.usings
# as "import <local> from <module>".
_JS_IMPORT = re.compile(r"""\bimport\s+(?:type\s+)?(?:([\w$]+)\s*,?\s*)?(?:\{([^}]*)\})?\s*(?:\*\s*as\s+([\w$]+))?\s*from\s*['"]([^'"]+)['"]""")
_JS_REQUIRE = re.compile(r"""\b(?:const|let|var)\s+(?:\{([^}]*)\}|([\w$]+))\s*=\s*require\(\s*['"]([^'"]+)['"]\s*\)""")
_PY_FROM = re.compile(r"^[ \t]*from[ \t]+(\.*[\w.]*)[ \t]+import[ \t]+(\([^)]*\)|[^\n#]+)", re.MULTILINE)
_IMPORT_LINE = re.compile(r"^import (\S+) from (\S+)$")


_local = threading.local()


def _pack():
    """One pack per thread: its native object refuses use from any thread but the one that made it, and
    runserver answers each request on its own thread. The Languages it returns can be shared: _language keeps
    its cache."""
    if not hasattr(_local, "pack"):
        _local.pack = pack_with_config(PackConfig(cache_dir=_CACHE_DIR) if _CACHE_DIR else None)
    return _local.pack


@cache
def _language(name: str) -> tuple[Language, Query]:
    lang = _pack().language(name)
    return lang, Query(lang, get_tags_query(name))


def _collapse(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= _MAX_TEXT else text[: _MAX_TEXT - 1] + "…"


@dataclass
class _Def:
    kind: str
    name: str
    node: Node


class _Extractor:
    def __init__(self) -> None:
        self.symbols: list[Symbol] = []
        self.call_sites: list[CallSite] = []
        self.files_with_errors: list[str] = []
        self.receivers: dict[str, str] = {}  # Go method id -> its receiver's type name
        self.imports: dict[str, list[str]] = {}  # file -> "import <local> from <module>"
        self._ids: set[str] = set()
        self._call_ids: set[str] = set()
        self.path, self.src, self.language = "", b"", ""

    def add_file(self, path: str, source: bytes, language: str) -> None:
        lang, query = _language(language)
        root = Parser(lang).parse(source).root_node
        if root.has_error:
            self.files_with_errors.append(path)
        self.path, self.src, self.language = path, source, language
        imports = _imports(source.decode("utf-8", errors="replace"), language)
        if imports:
            self.imports[path] = [f"import {local} from {module}" for local, module in imports.items()]
        defs: dict[tuple[int, int], _Def] = {}
        calls: list[tuple[Node, Node]] = []  # (the reference node, its @name node)
        for _, match in QueryCursor(query).matches(root):
            names = match.get("name")
            if not names:
                continue
            for capture, nodes in match.items():
                kind = capture.removeprefix("definition.")
                if _overload_signature(nodes[0]):
                    continue
                if kind in _FUNCTIONS or kind in _TYPES:
                    key = (nodes[0].start_byte, nodes[0].end_byte)
                    old = defs.get(key)
                    if old is None or _PREFER.index(kind) < _PREFER.index(old.kind):
                        defs[key] = _Def(kind, self._text(names[0]), nodes[0])
                elif capture == "reference.call" or (capture == "reference.class" and nodes[0].type in _NEW_NODES):
                    calls.append((nodes[0], names[0]))

        # Outer definitions first: a definition's container or parent is made before it.
        scopes: list[tuple[Node, Symbol]] = []
        for d in sorted(defs.values(), key=lambda d: (d.node.start_byte, -d.node.end_byte)):
            scopes.append((d.node, self._symbol(d, scopes)))
        functions = [(node, s) for node, s in scopes if s.kind in _FUNCTIONS]
        module: Symbol | None = None
        seen: set[tuple[int, int]] = set()
        for ref, name in calls:
            if (ref.start_byte, name.start_byte) in seen:  # two patterns matched the same call
                continue
            seen.add((ref.start_byte, name.start_byte))
            owner = _innermost(functions, ref)
            if owner is None:  # top-level code: it runs when the file is loaded
                module = module or self._module_symbol(root)
                owner = module
            self._call(owner, ref, name)

    # ---- symbols ------------------------------------------------------------------------------

    def _symbol(self, d: _Def, scopes: list[tuple[Node, Symbol]]) -> Symbol:
        enclosing = [s for node, s in scopes if _encloses(node, d.node)]
        inner = enclosing[-1] if enclosing else None
        container = inner if inner is not None and inner.kind in _TYPES else None  # declared in a class body
        parent = inner if inner is not None and inner.kind in _FUNCTIONS else None  # declared in a function
        kind = d.kind
        if kind in _FUNCTIONS and container is not None:
            constructor = _CONSTRUCTORS.get(self.language, container.name)
            kind = "constructor" if d.name == constructor else ("method" if kind == "function" else kind)
        prefix = inner.id.split(":", 1)[1] if inner is not None else ""
        receiver = self._go_receiver(d.node) if self.language == "go" and d.node.type == "method_declaration" else None
        if receiver:
            prefix = receiver  # func (g Greeter) Greet(): "Greeter.Greet", like a method declared in the type
        sym = Symbol(
            id=self._unique(f"{self.path}:{prefix + '.' if prefix else ''}{d.name}", d.node),
            name=d.name, kind=kind, signature=self._signature(d.node), location=self._location(d.node),
            origin="project", language=self.language,
            container_id=container.id if container else None, parent_id=parent.id if parent else None,
            parameters=self._parameters(d.node) if kind in _FUNCTIONS else {},
            bases=self._bases(d.node) if kind in _TYPES else [],
        )
        if receiver:
            self.receivers[sym.id] = receiver
        self.symbols.append(sym)
        return sym

    def _module_symbol(self, root: Node) -> Symbol:
        sym = Symbol(
            id=self._unique(f"{self.path}:<module>", root), name="<module>", kind="function",
            signature=f"top-level code of {PurePosixPath(self.path).name}",
            location=Location(file=self.path, start_line=1, end_line=root.end_point.row + 1),
            origin="project", language=self.language,
        )
        self.symbols.append(sym)
        return sym

    def _unique(self, base: str, node: Node) -> str:
        symbol_id = base if base not in self._ids else f"{base}@{node.start_point.row + 1}"
        self._ids.add(symbol_id)
        return symbol_id

    def _parameters(self, node: Node) -> dict[str, str]:
        """Name -> declared type ("" when none is written); a variadic one is keyed "...name"."""
        plist = node.child_by_field_name("parameters")
        if plist is None:  # const f = (a, b) => ...: the definition is the declarator, the function its value
            value = node.child_by_field_name("value")
            plist = value.child_by_field_name("parameters") if value is not None else None
        out: dict[str, str] = {}
        for p in plist.named_children if plist is not None else []:
            if p.type == "comment":
                continue
            names = p.children_by_field_name("name") or [p.child_by_field_name("pattern")]
            if names == [None]:
                names = [next((c for c in p.named_children if c.type in ("identifier", "variable_name")), p)]
            type_node = p.child_by_field_name("type")
            written = self._text(type_node).lstrip(":").strip() if type_node is not None else ""
            raw = self._text(p).lstrip()
            variadic = raw.startswith(("*", "...")) or "..." in raw
            for n in names:
                out[("..." if variadic else "") + self._text(n)] = written
        return out

    def _bases(self, node: Node) -> list[str]:
        out: list[str] = []
        for i, child in enumerate(node.children):
            if node.field_name_for_child(i) in ("name", "body", "type_parameters") or not child.is_named:
                continue
            stack = [child]
            while stack:
                n = stack.pop()
                if n.type == "keyword_argument":  # class A(Base, metaclass=M)
                    continue
                if n.type in _BASE_LEAVES:
                    out.append(self._text(n))
                stack.extend(reversed(n.named_children))
        return out

    def _go_receiver(self, node: Node) -> str | None:
        receiver = node.child_by_field_name("receiver")
        decl = receiver.named_children[0] if receiver is not None and receiver.named_children else None
        type_node = decl.child_by_field_name("type") if decl is not None else None
        return self._text(type_node).lstrip("*").split("[")[0].strip() or None if type_node is not None else None

    def _signature(self, node: Node) -> str:
        """The declaration up to its body, with Python decorators (Java annotations are inside the node)."""
        start = node.parent.start_byte if node.parent is not None and node.parent.type == "decorated_definition" \
            else node.start_byte
        body = node.child_by_field_name("body")
        end = body.start_byte if body is not None and body.start_byte > node.start_byte else node.end_byte
        return _collapse(self.src[start:end].decode("utf-8", errors="replace")).rstrip(" {:=>")

    # ---- call sites -----------------------------------------------------------------------------

    def _call(self, owner: Symbol, ref: Node, name: Node) -> None:
        # JS's query marks `obj.f(args)` by its arguments: climb to the node that holds both, the call.
        while ref.parent is not None and not (ref.start_byte <= name.start_byte and name.end_byte <= ref.end_byte):
            ref = ref.parent
        name_text = self._text(name)
        whole = self.src[ref.start_byte:name.end_byte].decode("utf-8", errors="replace") \
            if ref.start_byte <= name.start_byte else name_text
        callee = _SEPARATORS.sub(r"\1", _collapse(whole))
        is_new = ref.type in _NEW_NODES
        receiver = callee[: -len(name_text)] if name_text and callee.endswith(name_text) else ""
        receiver = re.sub(r"(\?\.|\.|->|::|:)$", "", receiver.removeprefix("new ")).strip() or None
        if is_new:
            receiver = None  # new a.b.C(): the qualifier names a namespace, not an object
        args_node = ref.child_by_field_name("arguments")
        args = None if args_node is None else [
            _collapse(self._text(a)) for a in args_node.named_children if a.type != "comment"]
        self._record(owner, name, ref, "new" if is_new else "call", callee, receiver, name_text, args)
        for a in args_node.named_children if args_node is not None else []:
            self._ref(owner, a)

    def _ref(self, owner: Symbol, arg: Node) -> None:
        """A bare name, or self.name, passed as an argument: maybe a function handed over to be called later."""
        if arg.type == "keyword_argument":  # Thread(target=worker)
            arg = arg.child_by_field_name("value") or arg
        if arg.type == "argument" and arg.named_child_count == 1:  # PHP wraps each argument
            arg = arg.named_children[0]
        text = self._text(arg)
        if arg.type == "identifier":
            # Java passes a method only as X::name: a bare name there is always a variable
            if self.language != "java" and text not in owner.parameters:
                self._record(owner, arg, arg, "ref", text, None, text, None)
        elif arg.type == "method_reference":  # Java this::run, Foo::bar
            receiver, _, method = text.rpartition("::")
            self._record(owner, arg, arg, "ref", text, receiver or None, method, None)
        elif m := re.fullmatch(r"(self|this|\$this)(\.|->)(\w+)", text):
            self._record(owner, arg, arg, "ref", text, m.group(1), m.group(3), None)

    def _record(self, owner: Symbol, anchor: Node, node: Node, kind: str, callee_text: str,
                receiver: str | None, name: str, args: list[str] | None) -> None:
        call_id = f"{self.path}:{anchor.start_point.row + 1}:{anchor.start_point.column + 1}"
        if call_id in self._call_ids:
            n = 2
            while f"{call_id}#{n}" in self._call_ids:
                n += 1
            call_id = f"{call_id}#{n}"
        self._call_ids.add(call_id)
        self.call_sites.append(CallSite(
            id=call_id, caller_id=owner.id, callee_text=callee_text, receiver=receiver,
            location=Location(file=self.path, start_line=anchor.start_point.row + 1, end_line=node.end_point.row + 1),
            name=name, kind=kind, args=args,
        ))

    def _text(self, node: Node | None) -> str:
        return "" if node is None else self.src[node.start_byte:node.end_byte].decode("utf-8", errors="replace")

    def _location(self, node: Node) -> Location:
        return Location(file=self.path, start_line=node.start_point.row + 1, end_line=node.end_point.row + 1)


def _overload_signature(node: Node) -> bool:
    """TypeScript overloads and `declare function`: a signature with no body; the implementation follows it.
    A signature in an interface is kept: it is the target of a call through the interface."""
    return node.type == "function_signature" or (node.type == "method_signature" and node.parent is not None
                                                  and node.parent.type == "class_body")


def _encloses(outer: Node, inner: Node) -> bool:
    return outer.start_byte <= inner.start_byte and inner.end_byte <= outer.end_byte and \
        (outer.start_byte, outer.end_byte) != (inner.start_byte, inner.end_byte)


def _innermost(functions: list[tuple[Node, Symbol]], node: Node) -> Symbol | None:
    best: tuple[Node, Symbol] | None = None
    for fn_node, sym in functions:
        if fn_node.start_byte <= node.start_byte and node.end_byte <= fn_node.end_byte:
            if best is None or fn_node.start_byte >= best[0].start_byte:
                best = (fn_node, sym)
    return best[1] if best else None


def extract(files: dict[str, bytes], languages: dict[str, str]) -> Extraction:
    """Parse every file whose language is in VERIFIED. `languages` maps a path to its detected language."""
    extractor = _Extractor()
    for path, source in files.items():
        if languages.get(path) in VERIFIED:
            extractor.add_file(path, source, languages[path])
    # Go declares methods outside the type: the receiver names it, in the same folder (= the same package).
    classes = {(str(PurePosixPath(s.location.file).parent), s.name): s for s in extractor.symbols if s.kind == "class"}
    by_id = {s.id: s for s in extractor.symbols}
    for method_id, type_name in extractor.receivers.items():
        method = by_id[method_id]
        cls = classes.get((str(PurePosixPath(method.location.file).parent), type_name))
        if cls is not None:
            method.container_id = cls.id
            method.parameters = {"<receiver>": type_name, **method.parameters}
    return Extraction(symbols=extractor.symbols, call_sites=extractor.call_sites, usings=extractor.imports,
                      files_with_errors=extractor.files_with_errors)


def _imports(text: str, language: str) -> dict[str, str]:
    """Local name -> the module it is imported from (JS/TS and Python; other languages qualify their calls)."""
    out: dict[str, str] = {}

    def names(listed: str, module: str) -> None:
        for item in listed.strip("()").split(","):
            item = item.strip().removeprefix("type ").strip()
            if item and item != "*":
                out[re.split(r"\s+as\s+|\s*:\s*", item)[-1].strip()] = module

    if _family(language) == "js":
        for default, listed, namespace, module in _JS_IMPORT.findall(text):
            if default:
                out[default] = module
            if namespace:
                out[namespace] = module
            names(listed, module)
        for listed, single, module in _JS_REQUIRE.findall(text):
            if single:
                out[single] = module
            names(listed, module)
    elif language == "python":
        for module, listed in _PY_FROM.findall(text):
            names(listed, module)
    return out


# ---- resolution ---------------------------------------------------------------------------------------

def resolve(extraction: Extraction) -> Resolution:
    return _Resolver(extraction).run()


class _Resolver:
    def __init__(self, extraction: Extraction):
        self.symbols = [s for s in extraction.symbols if s.language in VERIFIED]
        self.by_id = {s.id: s for s in self.symbols}
        self.call_sites = [c for c in extraction.call_sites if c.caller_id in self.by_id]
        self.functions: dict[str, list[Symbol]] = defaultdict(list)  # name -> functions, methods, constructors
        self.members: dict[str, dict[str, list[Symbol]]] = defaultdict(lambda: defaultdict(list))
        self.classes: dict[str, list[Symbol]] = defaultdict(list)
        self.imports = {file: dict(m.groups() for line in lines if (m := _IMPORT_LINE.match(line)))
                        for file, lines in extraction.usings.items()}
        self.files = {s.location.file for s in self.symbols}
        for s in self.symbols:
            if s.kind in _TYPES:
                self.classes[s.name].append(s)
            elif s.name != "<module>":
                self.functions[s.name].append(s)
                if s.container_id:
                    self.members[s.container_id][s.name].append(s)

    def run(self) -> Resolution:
        edges = [e for c in self.call_sites for e in self._resolve(c)]
        return Resolution(edges=edges, registrations=[], entry_points=self._entry_points())

    def _edge(self, c: CallSite, callee: Symbol | None, resolution: str, reason: str) -> Edge:
        return Edge(call_site_id=c.id, caller_id=c.caller_id, callee_id=callee.id if callee else None,
                    resolution=resolution, reason=reason)

    def _unresolved(self, c: CallSite, reason: str) -> list[Edge]:
        return [] if c.kind == "ref" else [self._edge(c, None, "unresolved", reason)]

    def _pick(self, c: CallSite, candidates: list[Symbol], resolution: str, reason: str) -> list[Edge]:
        """Same language family; narrowed by argument count; one edge each up to MAX_CANDIDATES."""
        owner = self.by_id[c.caller_id]
        candidates = [s for s in candidates if _family(s.language) == _family(owner.language)]
        if c.args is not None and len(candidates) > 1:
            candidates = [s for s in candidates if _accepts(s, len(c.args))] or candidates
        if c.kind == "ref":
            resolution, reason = "heuristic", f"{c.name} is passed as a value, to be called later; {reason}"
        if len(candidates) == 1:
            return [self._edge(c, candidates[0], resolution, reason)]
        if 1 < len(candidates) <= MAX_CANDIDATES:
            return [self._edge(c, s, "heuristic", f"{reason}; one of {len(candidates)} candidates") for s in candidates]
        if candidates:
            return self._unresolved(c, f"{len(candidates)} candidates named {c.name}; too many to guess")
        return []

    def _resolve(self, c: CallSite) -> list[Edge]:
        owner = self.by_id[c.caller_id]
        language = owner.language or ""
        found = self._by_scope(c, owner, language)
        if found is not None:
            return found
        if c.kind == "new":
            return self._unresolved(c, f"{c.name} is not in the parsed code")
        if c.kind == "ref":  # a bare name passed as a value is usually a variable: only scope may say otherwise
            return []
        if c.receiver and c.name in _COMMON_METHODS:
            return self._unresolved(c, f"{c.receiver}'s type is unknown and {c.name} is a common library method name")
        if c.receiver:
            by_name = [s for s in self.functions.get(c.name, []) if s.container_id and s.kind != "constructor"]
        else:
            by_name = [s for s in self.functions.get(c.name, [])
                       if not s.parent_id and (not s.container_id or language in _IMPLICIT_THIS)]
        return self._pick(c, by_name, "heuristic", f"matched by name only ({c.name}); imports are not read") \
            or self._unresolved(c, f"{c.name} is not in the parsed code")

    def _by_scope(self, c: CallSite, owner: Symbol, language: str) -> list[Edge] | None:
        """The answer when scope or a declared type decides; None when only a name match is left."""
        receiver = c.receiver
        if c.kind == "new" or (not receiver and c.name in self.classes and c.name not in self.functions):
            return self._new(c, owner)
        if receiver in _SELF.get(language, ()) or (receiver and receiver == self._go_receiver_name(owner)):
            cls = self.by_id.get(self._container_of(owner) or "")
            if cls is None:
                return None
            for current in self._class_and_bases(cls):
                members = self.members[current.id].get(c.name)
                if members:
                    how = f"declared in {cls.name}" if current is cls else f"inherited from {current.name}"
                    return self._pick(c, members, "resolved", f"{receiver}.{c.name}: {how}")
            return self._unresolved(c, f"{c.name} is not declared in {cls.name} or its parsed bases")
        if receiver:
            declared = self._declared_type(owner, receiver)
            bare = receiver[1:-1] if receiver.startswith("(") and receiver.endswith(")") else receiver
            instance = _INSTANCE.fullmatch(bare)  # (new Greeter())->greet(), Greeter().greet()
            cls = declared or self._one_class(instance.group(1) if instance else receiver, owner)
            if cls is not None:
                how = f"{receiver} is declared as {cls.name}" if declared else f"{receiver}.{c.name}"
                for current in self._class_and_bases(cls):
                    if self.members[current.id].get(c.name):
                        return self._pick(c, self.members[current.id][c.name], "resolved", how)
                return self._unresolved(c, f"{c.name} is not declared in {cls.name} or its parsed bases")
            module = self._module_functions(receiver, c.name, owner)
            if module:
                return self._pick(c, module, "heuristic", f"{receiver}.{c.name}: a file or folder named {receiver}")
            return None
        # Unqualified: functions declared in the caller's parents, its class (Java), its file, its Go package.
        parent: Symbol | None = owner
        while parent is not None:
            nested = [s for s in self.functions.get(c.name, []) if s.parent_id == parent.id]
            if nested:
                return self._pick(c, nested, "resolved", f"{c.name} is declared inside {parent.name}")
            parent = self.by_id.get(parent.parent_id or "")
        cls = self.by_id.get(self._container_of(owner) or "")
        if cls is not None and language in _IMPLICIT_THIS:
            for current in self._class_and_bases(cls):
                if self.members[current.id].get(c.name):
                    return self._pick(c, self.members[current.id][c.name], "resolved",
                                      f"{c.name} is declared in {current.name}")
        module = self.imports.get(owner.location.file, {}).get(c.name)
        if module is not None and c.kind != "ref":
            found = self._imported(c, module, owner)
            if found is not None:
                return found
        free = [s for s in self.functions.get(c.name, []) if not s.container_id and not s.parent_id]
        same_file = [s for s in free if s.location.file == owner.location.file]
        if same_file:
            return self._pick(c, same_file, "resolved", f"{c.name} is declared in the same file")
        if language == "go":
            folder = PurePosixPath(owner.location.file).parent
            package = [s for s in free if PurePosixPath(s.location.file).parent == folder]
            if package:
                return self._pick(c, package, "resolved", f"{c.name} is declared in the same Go package")
        return None

    def _imported(self, c: CallSite, module: str, owner: Symbol) -> list[Edge] | None:
        """f() where the file imports f: the module's file decides; a library import means not in the parsed code.
        None when the module is ours but f isn't declared in it (a re-export): left to the name match."""
        files = self._module_files(module, owner)
        if not files:
            if _family(owner.language) == "js" and module.startswith(("@/", "~/", "#")):
                return None  # a path alias from the bundler config, which we don't read
            return self._unresolved(c, f"{c.name} is imported from {module}, which is not in the parsed code")
        found = [s for s in self.functions.get(c.name, []) + self.classes.get(c.name, [])
                 if s.location.file in files and not s.container_id and not s.parent_id]
        if not found:
            return None
        functions = [s for s in found if s.kind in _FUNCTIONS]
        if functions:
            return self._pick(c, functions, "resolved", f"{c.name} is imported from {module}")
        return self._new(c, owner)

    def _module_files(self, module: str, owner: Symbol) -> set[str]:
        """The parsed files an import names: "./lib" or "../lib.js" (JS/TS), "pkg.lib" or ".lib" (Python)."""
        here = PurePosixPath(owner.location.file).parent
        if _family(owner.language) == "js":
            if not module.startswith("."):
                return set()
            parts: list[str] = []
            for part in (here / module).parts:
                if part == "..":
                    parts = parts[:-1]
                elif part != ".":
                    parts.append(part)
            base = re.sub(r"\.(m?[jt]sx?|cjs)$", "", "/".join(parts))
            return {f for f in self.files if re.sub(r"\.(m?[jt]sx?|cjs)$", "", f) in (base, f"{base}/index")}
        dots = len(module) - len(module.lstrip("."))
        path = module.lstrip(".").replace(".", "/")
        if dots:
            for _ in range(dots - 1):
                here = here.parent
            path = f"{here}/{path}".strip("/") if path else str(here)
            return {f for f in self.files if f in (f"{path}.py", f"{path}/__init__.py")}
        return {f for f in self.files if f.endswith((f"{path}.py", f"{path}/__init__.py"))
                and (f == f"{path}.py" or f.endswith(f"/{path}.py") or f.endswith(f"{path}/__init__.py"))}

    def _new(self, c: CallSite, owner: Symbol) -> list[Edge] | None:
        classes = [s for s in self.classes.get(c.name, []) if s.kind == "class"
                   and _family(s.language) == _family(owner.language)]
        if not classes:
            return None
        if len(classes) > 1:
            return self._pick(c, classes, "heuristic", f"new {c.name}")
        cls = classes[0]
        constructors = [s for group in self.members[cls.id].values() for s in group if s.kind == "constructor"]
        if constructors:
            return self._pick(c, constructors, "resolved", f"new {cls.name}")
        return [self._edge(c, cls, "resolved", f"implicit constructor of {cls.name}")]

    def _class_and_bases(self, cls: Symbol) -> list[Symbol]:
        out, queue = [], [cls]
        while queue and len(out) < 20:
            current = queue.pop(0)
            if current in out:
                continue
            out.append(current)
            queue.extend(b for name in current.bases if (b := self._one_class(name, current)) is not None)
        return out

    def _container_of(self, sym: Symbol | None) -> str | None:
        while sym is not None and sym.container_id is None and sym.parent_id:
            sym = self.by_id.get(sym.parent_id)  # a closure inside a method: the method's class
        return sym.container_id if sym is not None else None

    def _go_receiver_name(self, sym: Symbol | None) -> str | None:
        while sym is not None and sym.parent_id:
            sym = self.by_id.get(sym.parent_id)
        if sym is None or sym.language != "go" or "<receiver>" not in sym.parameters:
            return None
        m = re.match(r"func\s*\(\s*(\w+)", sym.signature)
        return m.group(1) if m else None

    def _declared_type(self, owner: Symbol, receiver: str) -> Symbol | None:
        """A parameter declared as a parsed class: `void f(Greeter g) { g.greet(); }`."""
        sym: Symbol | None = owner
        while sym is not None:
            written = sym.parameters.get(receiver)
            if written:
                name = re.split(r"[<\[|]", written.lstrip("*&?").strip())[0].split(".")[-1].split("\\")[-1]
                return self._one_class(name, owner)
            sym = self.by_id.get(sym.parent_id or "")
        return None

    def _one_class(self, name: str, near: Symbol) -> Symbol | None:
        found = [s for s in self.classes.get(name, []) if _family(s.language) == _family(near.language)]
        return found[0] if len(found) == 1 else None

    def _module_functions(self, receiver: str, name: str, owner: Symbol) -> list[Symbol]:
        """utils.fmt() / pkg.Func(): free functions in a file or folder named like the receiver."""
        last = receiver.split(".")[-1]
        return [s for s in self.functions.get(name, [])
                if not s.container_id and not s.parent_id and _family(s.language) == _family(owner.language)
                and last in (PurePosixPath(s.location.file).stem, PurePosixPath(s.location.file).parent.name)]

    def _entry_points(self) -> dict[str, str]:
        entries: dict[str, str] = {}
        for s in self.symbols:
            if s.name == "<module>":
                entries[s.id] = "top-level"
            elif s.kind in _FUNCTIONS:
                if s.name == "main" and not s.parent_id:
                    entries[s.id] = "main"
                for pattern, kind in _ENTRY_PATTERNS:
                    if pattern.search(s.signature):
                        entries[s.id] = kind
        return entries


def _family(language: str | None) -> str:
    return "js" if language in ("javascript", "typescript", "tsx") else language or ""


def _accepts(sym: Symbol, count: int) -> bool:
    """Could `sym` take `count` arguments? Defaults aren't read, so fewer always fit."""
    params = [p for p in sym.parameters if p not in ("self", "cls", "<receiver>")]
    return any(p.startswith("...") for p in params) or count <= len(params)
