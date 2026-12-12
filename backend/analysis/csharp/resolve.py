"""C# adapter: resolve call sites into edges (step 11 of docs/pipeline-sequence.md).

Every call site is resolved on its own, against indexes built once, so the whole pass is linear
in the number of symbols and call sites. No call site waits on another, so there is no traversal
and no ordering to get wrong.

Typing a receiver never recurses through the call graph: C# methods declare their return type, so
`_factory.Create().Run()` is typed from Create's signature without looking inside Create.

Labels, as in CLAUDE.md:
- resolved: the target follows from declared types (a field's type, a static call, an overload).
- heuristic: a guess with a stated reason (DI picked the implementation, one of 2 implementations,
  an extension method matched by name, a method passed as a delegate).
- unresolved: no target in the parsed code; callee_id is None and the reason says why.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from sourcehack2026.models import CallSite, Edge, Extraction, Registration, Resolution, Symbol

MAX_CANDIDATES = 3  # more possible targets than this and the call is unresolved, not a fan-out

_LIFETIMES = {
    "AddScoped": "scoped", "TryAddScoped": "scoped", "AddKeyedScoped": "scoped",
    "AddSingleton": "singleton", "TryAddSingleton": "singleton", "AddKeyedSingleton": "singleton",
    "AddTransient": "transient", "TryAddTransient": "transient", "AddKeyedTransient": "transient",
    "AddHostedService": "singleton",  # hosted services live as long as the app
    "AddDbContext": "scoped",
    "AddHttpClient": "transient",     # typed clients: AddHttpClient<IFoo, Foo>()
}
# Registrations whose arguments configure options instead of building the implementation.
_SELF_REGISTERING = {"AddHostedService", "AddDbContext", "AddHttpClient"}
_DI_LOOKUPS = {"GetRequiredService", "GetService", "GetRequiredKeyedService", "GetKeyedService"}
_ENTRY_BASES = {
    "ControllerBase": "controller", "Controller": "controller",
    "BackgroundService": "hosted-service", "IHostedService": "hosted-service",
    "IMiddleware": "middleware",
}
_ENTRY_METHODS = {
    "hosted-service": {"ExecuteAsync", "StartAsync"},
    "middleware": {"Invoke", "InvokeAsync"},
}

_IDENT = re.compile(r"[A-Za-z_]\w*")
_TYPE = r"[A-Za-z_][\w.]*(?:<[\w.,<>\s\[\]?]*>)?(?:\[\])?\??"
_NEW = re.compile(rf"^new\s+({_TYPE})\s*[({{]")
_CAST = re.compile(rf"^\(+({_TYPE})\)\s*[\w.]+\)*$")
_AS = re.compile(rf"^\(.+\s+as\s+({_TYPE})\)$")
_CALL_SEGMENT = re.compile(r"^([A-Za-z_]\w*)(?:<(.*)>)?\((.*)\)$", re.DOTALL)
_TYPEOF = re.compile(r"typeof\(\s*([^()]+?)\s*\)")
_POSITION = re.compile(r":(\d+):(\d+)(?:#\d+)?$")


_KEYWORD_TYPES = {"string", "object", "int", "long", "short", "byte", "sbyte", "uint", "ulong", "ushort",
                  "bool", "char", "double", "float", "decimal", "nint", "nuint", "dynamic"}


@dataclass(frozen=True)
class _Type:
    name: str               # as written: "IUserInfo", "ILogger<UserInfoService>"
    symbol: Symbol | None   # the parsed class or interface; None for a type we didn't parse
    static: bool = False    # the receiver is the type itself: Helpers.Trim(s)
    past: bool = False      # the receiver goes on past `name`, out of the parsed code: Regex.Match(s).Groups


def resolve(extraction: Extraction) -> Resolution:
    return _Resolver(extraction).run()


def split_type(written: str) -> tuple[str | None, str]:
    """'global::UAParser.Parser?' -> ('Parser', 'UAParser'); arrays and tuples -> (None, '')."""
    text = written.strip().removeprefix("global::").rstrip("?")
    if not text or text.endswith("]") or text.startswith("("):
        return None, ""
    qualifier, _, simple = text.split("<", 1)[0].rpartition(".")
    return (simple or None), qualifier


def _segments(text: str) -> list[str]:
    """'a.B(x.y).C' -> ['a', 'B(x.y)', 'C']: split on . and ?. outside brackets and strings."""
    parts, current, depth, i, in_string = [], [], 0, 0, False
    while i < len(text):
        ch = text[i]
        if in_string:
            current.append(ch)
            if ch == "\\":
                current.append(text[i + 1: i + 2])
                i += 1
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
            current.append(ch)
        elif ch in "([<{":
            depth += 1
            current.append(ch)
        elif ch in ")]>}":
            depth -= 1
            current.append(ch)
        elif depth == 0 and (ch == "." or text.startswith("?.", i)):
            parts.append("".join(current).rstrip("!"))
            current = []
            i += 2 if ch == "?" else 1
            continue
        else:
            current.append(ch)
        i += 1
    parts.append("".join(current).rstrip("!"))
    return [p.strip() for p in parts if p.strip()]


def _position(call_site: CallSite) -> tuple[int, int]:
    match = _POSITION.search(call_site.id)
    return (int(match.group(1)), int(match.group(2))) if match else (0, 0)


def _accepts(method: Symbol, count: int) -> bool:
    """Could `method` take `count` arguments? Optional and params parameters widen the range."""
    total = len(method.parameters)
    optional = method.signature.count("=")
    if "params " in method.signature and count >= total - 1:
        return True
    return total - optional <= count <= total


class _Resolver:
    def __init__(self, extraction: Extraction):
        self.ex = extraction
        self.by_id = {s.id: s for s in extraction.symbols}
        self.types: dict[str, list[Symbol]] = defaultdict(list)                  # simple name -> classes
        self.members: dict[str, dict[str, list[Symbol]]] = defaultdict(lambda: defaultdict(list))
        self.nested: dict[str, dict[str, list[Symbol]]] = defaultdict(lambda: defaultdict(list))
        self.extensions: dict[str, list[Symbol]] = defaultdict(list)            # name -> extension methods
        self.news: dict[str, list[CallSite]] = defaultdict(list)                # caller -> `new` sites
        for s in extraction.symbols:
            if s.kind in ("class", "interface"):
                self.types[s.name].append(s)
            elif s.kind == "function" and s.parent_id:
                self.nested[s.parent_id][s.name].append(s)
            elif s.kind in ("method", "constructor") and s.container_id:
                key = s.name if s.kind == "method" else (".cctor" if "..cctor(" in s.id else ".ctor")
                self.members[s.container_id][key].append(s)
                if s.kind == "method" and "(this " in s.signature:
                    self.extensions[s.name].append(s)
        for c in extraction.call_sites:
            if c.kind == "new":
                self.news[c.caller_id].append(c)
        self._ancestors_cache: dict[str, list[Symbol]] = {}
        self._receiver_cache: dict[tuple[str, str], _Type | None] = {}
        self._implementations: dict[str, list[Symbol]] | None = None
        self.registrations: list[Registration] = []
        self._registered: dict[str, list[Registration]] = defaultdict(list)    # service simple name -> regs
        self._hosted: list[Registration] = []

    def run(self) -> Resolution:
        self._collect_registrations()
        edges: list[Edge] = []
        for call_site in self.ex.call_sites:
            edges.extend(self._resolve(call_site))
        return Resolution(edges=edges, registrations=self.registrations, entry_points=self._entry_points())

    # ---- types -----------------------------------------------------------------------------

    def lookup_type(self, written: str, context: Symbol | None) -> Symbol | None:
        """The parsed class or interface a written type name means, preferring nearby namespaces."""
        simple, qualifier = split_type(written)
        if simple is None:
            return None
        candidates = self.types.get(simple, [])
        if qualifier:
            candidates = [c for c in candidates if c.id.rpartition(".")[0].endswith(qualifier)]
        if len(candidates) <= 1:
            return candidates[0] if candidates else None
        here = self._class_of(context)
        here_id = here.id if here else ""
        usings = self.ex.usings.get(context.location.file, []) if context else []

        def score(candidate: Symbol) -> int:
            prefix = candidate.id.rpartition(".")[0]
            return (4 * (prefix in (here_id, here_id.rpartition(".")[0]))
                    + 2 * (prefix in usings) + (candidate.origin == "project"))

        return max(candidates, key=score)

    def _class_of(self, sym: Symbol | None) -> Symbol | None:
        if sym is None:
            return None
        if sym.kind in ("class", "interface"):
            return sym
        return self.by_id.get(sym.container_id) if sym.container_id else None

    def _ancestors(self, cls: Symbol) -> list[Symbol]:
        """cls, then its parsed base classes and interfaces, nearest first. Cycles (broken code) are cut."""
        cached = self._ancestors_cache.get(cls.id)
        if cached is not None:
            return cached
        out, seen, queue = [], {cls.id}, [cls]
        while queue:
            current = queue.pop(0)
            out.append(current)
            for base in current.bases:
                parent = self.lookup_type(base, current)
                if parent is not None and parent.id not in seen:
                    seen.add(parent.id)
                    queue.append(parent)
        self._ancestors_cache[cls.id] = out
        return out

    def _base_names(self, cls: Symbol) -> set[str]:
        """Simple names of every base, parsed or not: {'BaseController', 'ControllerBase'}."""
        return {split_type(b)[0] or b for a in self._ancestors(cls) for b in a.bases}

    def implementations(self, interface: Symbol) -> list[Symbol]:
        if self._implementations is None:
            self._implementations = defaultdict(list)
            for candidates in self.types.values():
                for cls in candidates:
                    if cls.kind != "class":
                        continue
                    for ancestor in self._ancestors(cls)[1:]:
                        if ancestor.kind == "interface":
                            self._implementations[ancestor.id].append(cls)
        return self._implementations.get(interface.id, [])

    def _methods(self, cls: Symbol, name: str) -> list[Symbol]:
        """Methods called `name` on cls or its nearest base that declares one (an override hides the base)."""
        for ancestor in self._ancestors(cls):
            found = self.members[ancestor.id].get(name)
            if found:
                return list(found)
        return []

    def _member_type(self, cls: Symbol, name: str) -> tuple[str, Symbol] | None:
        for ancestor in self._ancestors(cls):
            if name in ancestor.fields:
                return ancestor.fields[name], ancestor
            if name in ancestor.parameters:  # primary constructor parameter
                return ancestor.parameters[name], ancestor
        return None

    def _variable_type(self, owner: Symbol, name: str) -> tuple[str, Symbol] | None:
        """A local or parameter of owner or the functions around it, then a field of its class."""
        fn: Symbol | None = owner
        while fn is not None:
            for scope in (fn.locals, fn.parameters):
                if name in scope:
                    return (scope[name], fn) if scope[name] != "?" else None
            fn = self.by_id.get(fn.parent_id) if fn.parent_id else None
        cls = self._class_of(owner)
        return self._member_type(cls, name) if cls else None

    # ---- receivers -------------------------------------------------------------------------

    def type_of(self, owner: Symbol, receiver: str) -> _Type | None:
        key = (owner.id, receiver)
        if key not in self._receiver_cache:
            self._receiver_cache[key] = None  # guard: a receiver never waits on itself
            self._receiver_cache[key] = self._type_segments(owner, _segments(receiver))
        return self._receiver_cache[key]

    def _type_segments(self, owner: Symbol, segments: list[str]) -> _Type | None:
        if not segments:
            return None
        current = self._type_first(owner, segments[0])
        start = 1
        if current is None:  # maybe a namespace-qualified type: UAParser.Parser, System.IO.File
            for k in range(2, len(segments) + 1):
                if not all(_IDENT.fullmatch(s) for s in segments[:k]):
                    break
                found = self.lookup_type(".".join(segments[:k]), owner)
                if found is not None:
                    current, start = _Type(".".join(segments[:k]), found, static=True), k
                    break
        if current is None:
            if segments[0][:1].isupper() and _IDENT.fullmatch(segments[0]):
                # A type or namespace we didn't parse: Task, Environment, DotNetEnv.Env.
                names = []
                for s in segments:
                    if not _IDENT.fullmatch(s):
                        break
                    names.append(s)
                return _Type(".".join(names), None, static=True, past=len(names) < len(segments))
            return None
        for segment in segments[start:]:
            di = _CALL_SEGMENT.match(segment)
            if di and di.group(1) in _DI_LOOKUPS and di.group(2):  # sp.GetRequiredService<IClock>()
                current = _Type(di.group(2), self.lookup_type(di.group(2), owner))
                continue
            if current.symbol is None:
                return _Type(current.name, None, past=True)  # the rest is outside the parsed code
            current = self._type_member(current, segment, owner)
            if current is None:
                return None
        return current

    def _type_first(self, owner: Symbol, segment: str) -> _Type | None:
        if segment == "this":
            cls = self._class_of(owner)
            return _Type(cls.name, cls) if cls else None
        if segment == "base":
            cls = self._class_of(owner)
            if cls is None or not cls.bases:
                return None
            return _Type(cls.bases[0], self.lookup_type(cls.bases[0], cls))
        if segment in _KEYWORD_TYPES:  # string.Join(...)
            return _Type(segment, None, static=True)
        if segment.startswith(('"', '$"', '@"')):
            return _Type("string", None)
        if segment.startswith("typeof("):
            return _Type("Type", None)
        for pattern in (_NEW, _CAST, _AS):
            match = pattern.match(segment)
            if match:
                return _Type(match.group(1), self.lookup_type(match.group(1), owner))
        call = _CALL_SEGMENT.match(segment)
        if call:  # GetRunner().Run(): an unqualified call's return type
            methods = self._unqualified(owner, call.group(1))
            returns = methods[0].return_type if methods else None
            return _Type(returns, self.lookup_type(returns, methods[0])) if returns else None
        if not _IDENT.fullmatch(segment):
            return None
        variable = self._variable_type(owner, segment)
        if variable is not None:
            written, where = variable
            if written.startswith("="):  # var parser = Parser.GetDefault(): typed from the initializer
                return self.type_of(where, written[1:])
            return _Type(written, self.lookup_type(written, where))
        found = self.lookup_type(segment, owner)
        return _Type(segment, found, static=True) if found else None

    def _type_member(self, current: _Type, segment: str, owner: Symbol) -> _Type | None:
        assert current.symbol is not None
        call = _CALL_SEGMENT.match(segment)
        if call:
            methods = self._methods(current.symbol, call.group(1)) or self.extensions.get(call.group(1), [])
            returns = methods[0].return_type if methods else None
            return _Type(returns, self.lookup_type(returns, methods[0])) if returns else None
        name = segment.split("[", 1)[0]
        if not _IDENT.fullmatch(name):
            return None
        member = self._member_type(current.symbol, name)
        if member is not None:
            if name != segment:  # Items[0]: element types aren't tracked
                return None
            written, where = member
            return _Type(written, self.lookup_type(written, where))
        if current.static:  # Outer.Inner
            nested = [t for t in self.types.get(name, []) if t.id.rpartition(".")[0] == current.symbol.id]
            if nested:
                return _Type(name, nested[0], static=True)
        return None

    def _unqualified(self, owner: Symbol, name: str) -> list[Symbol]:
        """Foo(): a local function in scope, else a method of the caller's class or its bases."""
        fn: Symbol | None = owner
        while fn is not None:
            found = self.nested[fn.id].get(name)
            if found:
                return list(found)
            fn = self.by_id.get(fn.parent_id) if fn.parent_id else None
        cls = self._class_of(owner)
        return self._methods(cls, name) if cls else []

    # ---- call sites ------------------------------------------------------------------------

    def _resolve(self, call_site: CallSite) -> list[Edge]:
        owner = self.by_id.get(call_site.caller_id)
        if owner is None:
            return []
        if call_site.kind == "new":
            return self._resolve_new(call_site, owner)
        if call_site.kind == "ref":
            return self._resolve_ref(call_site, owner)
        return self._resolve_call(call_site, owner)

    def _edge(self, call_site: CallSite, callee: Symbol | None, resolution: str, reason: str) -> Edge:
        return Edge(call_site_id=call_site.id, caller_id=call_site.caller_id,
                    callee_id=callee.id if callee else None, resolution=resolution, reason=reason)

    def _unresolved(self, call_site: CallSite, reason: str) -> list[Edge]:
        return [self._edge(call_site, None, "unresolved", reason)]

    def _pick(self, call_site: CallSite, candidates: list[Symbol], resolution: str, reason: str,
              extra_args: int = 0) -> list[Edge]:
        """One edge for a single match; up to MAX_CANDIDATES heuristic edges; beyond that, unresolved."""
        if call_site.args is not None and len(candidates) > 1:
            fitting = [c for c in candidates if _accepts(c, len(call_site.args) + extra_args)]
            candidates = fitting or candidates
        if len(candidates) == 1:
            return [self._edge(call_site, candidates[0], resolution, reason)]
        if len(candidates) <= MAX_CANDIDATES:
            return [self._edge(call_site, c, "heuristic", f"{reason}; one of {len(candidates)} overloads")
                    for c in candidates]
        return self._unresolved(call_site, f"{reason}; {len(candidates)} overloads fit")

    def _resolve_new(self, call_site: CallSite, owner: Symbol) -> list[Edge]:
        if not call_site.name:
            return self._unresolved(call_site, "target-typed new() with no declared type")
        written = call_site.callee_text.removeprefix("new ") if call_site.callee_text != "new()" else call_site.name
        cls = self.lookup_type(written, owner)
        if cls is None:
            return self._unresolved(call_site, f"{call_site.name} is not in the parsed code")
        constructors = self.members[cls.id].get(".ctor", [])
        if not constructors:
            return [self._edge(call_site, cls, "resolved", f"implicit or primary constructor of {cls.name}")]
        return self._pick(call_site, constructors, "resolved", f"new {cls.name}")

    def _resolve_ref(self, call_site: CallSite, owner: Symbol) -> list[Edge]:
        if call_site.receiver is None:
            if self._variable_type(owner, call_site.name) is not None:
                return []  # a variable, not a method
            methods = self._unqualified(owner, call_site.name)
        else:
            typed = self.type_of(owner, call_site.receiver)
            methods = self._methods(typed.symbol, call_site.name) if typed and typed.symbol else []
        if not methods:
            return []  # a property, constant or variable: not a delegate
        reason = f"{call_site.name} passed as a delegate"
        if len(methods) > MAX_CANDIDATES:
            return self._unresolved(call_site, f"{reason}; {len(methods)} overloads")
        return [self._edge(call_site, m, "heuristic", reason) for m in methods]

    def _resolve_call(self, call_site: CallSite, owner: Symbol) -> list[Edge]:
        if call_site.name in _DI_LOOKUPS and call_site.type_args:
            edges = self._from_container(call_site, call_site.type_args[0], owner)
            if edges:
                return edges

        if call_site.receiver is None:
            variable = self._variable_type(owner, call_site.name)  # locals and parameters come first in C#
            if variable is not None:  # selector(x) with Func<string, string> selector
                written = variable[0]
                if written.startswith("="):
                    return self._unresolved(call_site, f"`{call_site.name}` holds a delegate returned by {written[1:]}")
                return self._unresolved(call_site, f"`{call_site.name}` is a {written} delegate, set elsewhere")
            methods = self._unqualified(owner, call_site.name)
            if methods:
                return self._pick(call_site, methods, "resolved", f"{call_site.name} in scope")
            cls = self._class_of(owner)
            where = f"{cls.name} or its parsed bases" if cls else "scope"
            return self._unresolved(call_site, f"{call_site.name} is not declared in {where}")

        typed = self.type_of(owner, call_site.receiver)
        if typed is None or typed.symbol is None:
            extension = self._extension(call_site, typed)
            if extension:
                return extension
            if typed is None:
                return self._unresolved(call_site, f"can't tell the type of `{call_site.receiver}`")
            if typed.past:
                return self._unresolved(
                    call_site, f"`{call_site.receiver}` goes through {typed.name}, which is not in the parsed code")
            return self._unresolved(call_site, f"{typed.name} is not in the parsed code")

        methods = self._methods(typed.symbol, call_site.name)
        if not methods:
            return self._extension(call_site, typed) or self._unresolved(
                call_site, f"{typed.symbol.name} has no parsed member {call_site.name}")
        how = f"static call on {typed.name}" if typed.static else f"`{call_site.receiver}` is {typed.name}"
        if typed.symbol.kind == "interface":
            return self._dispatch(call_site, typed.symbol, methods, how)
        return self._pick(call_site, methods, "resolved", how)

    def _dispatch(self, call_site: CallSite, interface: Symbol, declared: list[Symbol], how: str) -> list[Edge]:
        """A call through an interface goes to an implementation: DI's choice, else the parsed ones."""
        registered = [self.by_id[r.implementation_id] for r in self._registrations_of(interface)
                      if r.implementation_id in self.by_id]
        if registered:
            impls, via = registered[-1:], "DI registers"  # the last registration wins, as in ASP.NET Core
        else:
            impls, via = self.implementations(interface), "implemented by"
        if not impls:
            return self._pick(call_site, declared, "resolved", f"{how}; no implementation in the parsed code")
        if len(impls) > MAX_CANDIDATES:
            return self._unresolved(call_site, f"{how}; {len(impls)} implementations")

        edges: list[Edge] = []
        for impl in impls:
            targets = self._methods(impl, call_site.name) or declared
            if len(impls) == 1:
                reason = f"{how}; {via} {impl.name}"
            else:
                reason = f"{how}; one of {len(impls)} implementations ({impl.name})"
            edges.extend(self._pick(call_site, targets, "heuristic", reason))
        return edges

    def _extension(self, call_site: CallSite, typed: _Type | None) -> list[Edge]:
        """x.AddDemo() can be a static `AddDemo(this IServiceCollection services)` in the parsed code."""
        candidates = self.extensions.get(call_site.name, [])
        if not candidates:
            return []
        if typed is not None and not typed.past:
            wanted = split_type(typed.name)[0]
            matching = [c for c in candidates  # `this object o` takes any receiver
                        if split_type(next(iter(c.parameters.values()), ""))[0] in (wanted, "object", "Object")]
            if matching:
                return self._pick(call_site, matching, "resolved", f"extension method on {wanted}", extra_args=1)
        return self._pick(call_site, candidates, "heuristic",
                          f"extension method {call_site.name}, matched by name", extra_args=1)

    def _from_container(self, call_site: CallSite, service: str, owner: Symbol) -> list[Edge]:
        """sp.GetRequiredService<IClock>(): the container builds the registered implementation."""
        target = self.lookup_type(service, owner)
        regs = self._registrations_of(target) if target else self._registered.get(split_type(service)[0] or "", [])
        impl = self.by_id.get(regs[-1].implementation_id or "") if regs else None
        if impl is None:
            return []
        constructors = self.members[impl.id].get(".ctor", [])
        # The container uses the constructor with the most parameters it can satisfy.
        callee = max(constructors, key=lambda c: len(c.parameters)) if constructors else impl
        return [self._edge(call_site, callee, "heuristic", f"{service} resolved from DI: {impl.name}")]

    # ---- DI registrations ------------------------------------------------------------------

    def _collect_registrations(self) -> None:
        for call_site in self.ex.call_sites:
            lifetime = _LIFETIMES.get(call_site.name) if call_site.kind == "call" else None
            if lifetime is None or (call_site.name == "AddHttpClient" and not call_site.type_args):
                continue
            service, implementation = self._registration_types(call_site)
            if service is None:
                continue
            owner = self.by_id.get(call_site.caller_id)
            service_sym = self.lookup_type(service, owner)
            impl_sym = self.lookup_type(implementation, owner) if implementation else None
            registration = Registration(
                service=service,
                implementation=implementation,
                service_id=service_sym.id if service_sym else None,
                implementation_id=impl_sym.id if impl_sym else None,
                lifetime=lifetime,
                call_site_id=call_site.id,
            )
            self.registrations.append(registration)
            self._registered[split_type(service)[0] or service].append(registration)
            if call_site.name == "AddHostedService":
                self._hosted.append(registration)

    def _registration_types(self, call_site: CallSite) -> tuple[str | None, str | None]:
        type_args, args = call_site.type_args, call_site.args or []
        if len(type_args) >= 2:
            return type_args[0], type_args[1]
        if len(type_args) == 1:
            if not args or call_site.name in _SELF_REGISTERING:
                return type_args[0], type_args[0]
            made = self._new_inside(call_site)  # AddScoped<IClock>(sp => new SystemClock())
            return type_args[0], made           # None: an instance or a factory we can't read
        typeofs = [m.group(1) for a in args for m in _TYPEOF.finditer(a)]  # AddScoped(typeof(IFoo), typeof(Foo))
        if typeofs:
            return typeofs[0], typeofs[-1]
        return None, None

    def _new_inside(self, call_site: CallSite) -> str | None:
        """The first `new X(...)` inside the registration call's arguments."""
        start, end = _position(call_site), call_site.location.end_line
        inside = [n for n in self.news.get(call_site.caller_id, [])
                  if n.location.file == call_site.location.file and start < _position(n)
                  and n.location.start_line <= end and n.name]
        return min(inside, key=_position).name if inside else None

    def _registrations_of(self, service: Symbol) -> list[Registration]:
        return [r for r in self._registered.get(service.name, []) if r.service_id in (service.id, None)]

    # ---- entry points ----------------------------------------------------------------------

    def _entry_points(self) -> dict[str, str]:
        """Where execution starts. The framework calls most of these by reflection, so no edge leads in."""
        entries: dict[str, str] = {}
        for s in self.ex.symbols:
            if s.origin != "project":
                continue
            if s.kind == "lambda":
                entries[s.id] = "minimal-api"
            elif s.kind == "function" and s.name == "<Main>$":
                entries[s.id] = "main"
            elif s.kind == "method" and s.name == "Main" and "static" in s.signature:
                entries[s.id] = "main"
            elif s.kind == "class":
                for base in self._base_names(s):
                    kind = _ENTRY_BASES.get(base)
                    if kind:
                        self._mark_methods(entries, s, kind)
        for call_site in self.ex.call_sites:  # app.UseMiddleware<TimingMiddleware>()
            if call_site.name == "UseMiddleware" and call_site.type_args:
                cls = self.lookup_type(call_site.type_args[0], self.by_id.get(call_site.caller_id))
                if cls is not None:
                    self._mark_methods(entries, cls, "middleware")
        for registration in self._hosted:  # AddHostedService<Worker>()
            impl = self.by_id.get(registration.implementation_id or "")
            if impl is not None:
                self._mark_methods(entries, impl, "hosted-service")
        return entries

    def _mark_methods(self, entries: dict[str, str], cls: Symbol, kind: str) -> None:
        wanted = _ENTRY_METHODS.get(kind)
        for name, methods in self.members[cls.id].items():
            for m in methods:
                if m.kind != "method":
                    continue
                if wanted is not None and name in wanted:
                    entries[m.id] = kind
                elif wanted is None and "public " in m.signature and "static " not in m.signature:
                    entries[m.id] = kind  # every public action of a controller
