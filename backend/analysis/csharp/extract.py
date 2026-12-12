"""C# adapter: extract symbols and call sites (steps 9-10 of docs/pipeline-sequence.md).

Syntax only: nothing here decides where a call goes. Each CallSite records the call as written
(receiver, name, type arguments, argument texts). Each Symbol records the type facts the resolver
needs to type a receiver later (fields, parameters, locals, bases), so no file is parsed twice.

Which symbol owns a call:
- a call inside a method, constructor or local function belongs to it, lambdas included;
- a call in a field initializer or a property accessor belongs to the enclosing class;
- a call in top-level statements (a modern Program.cs) belongs to a synthetic `Program.<Main>$`,
  the name the C# compiler gives it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Literal

import tree_sitter_c_sharp
from tree_sitter import Language, Node, Parser

from sourcehack2026.models import CallSite, Extraction, Location, Symbol

CSHARP = Language(tree_sitter_c_sharp.language())

_TYPE_KINDS = {
    "class_declaration": "class",
    "struct_declaration": "class",
    "record_declaration": "class",  # records and record structs
    "interface_declaration": "interface",
}
_FUNCTION_KINDS = {
    "method_declaration": "method",
    "constructor_declaration": "constructor",
    "local_function_statement": "function",
}
_CALLS = {"invocation_expression", "object_creation_expression", "implicit_object_creation_expression"}
_LAMBDAS = {"lambda_expression", "anonymous_method_expression"}
# Minimal API routes: a lambda passed to these runs per request, not at startup.
_MAP_METHODS = {"Map", "MapGet", "MapPost", "MapPut", "MapDelete", "MapPatch", "MapMethods", "MapFallback"}
_STRINGS = {"string_literal", "verbatim_string_literal", "raw_string_literal", "interpolated_string_expression"}
# `var x = <one of these>`: the type comes from the expression, which the resolver types.
_TYPED_LATER = {"invocation_expression", "member_access_expression", "conditional_access_expression", "identifier"}
# Never descended into: nothing in them runs as a call at runtime.
_SKIP = {"attribute_list", "enum_declaration", "delegate_declaration", "comment"}
_MAX_TEXT = 200
_TOP_LEVEL_ID = "Program.<Main>$"


@dataclass(frozen=True)
class _Scope:
    namespace: str
    type_sym: Symbol | None = None  # innermost class, struct, record or interface
    owner: Symbol | None = None     # the symbol that owns a call found here


def extract(
    files: dict[str, bytes],
    origin: Literal["project", "library"] = "project",
    package: str | None = None,
) -> Extraction:
    """Parse every .cs file. `files` maps a repo-relative path to the file's bytes."""
    extractor = _Extractor(origin, package)
    parser = Parser(CSHARP)
    for path, source in files.items():
        if path.endswith(".cs"):
            extractor.add_file(path, source, parser)
    return Extraction(
        symbols=extractor.symbols,
        call_sites=extractor.call_sites,
        usings=extractor.usings,
        files_with_errors=extractor.files_with_errors,
    )


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _cap(text: str) -> str:
    text = _collapse(text)
    return text if len(text) <= _MAX_TEXT else text[: _MAX_TEXT - 1] + "…"


def _code(text: str) -> str:
    """A receiver or callee as one line: 'builder.Services\\n    .AddScoped<A, B>()' -> 'builder.Services.AddScoped<A, B>()'."""
    return _cap(re.sub(r"\s*(\?\.|\.|->)\s*", r"\1", _collapse(text)))


def _norm_type(text: str) -> str:
    """'Dictionary<string, int>' -> 'Dictionary<string,int>', so ids don't depend on spacing."""
    return re.sub(r"\s*([<>,\[\]])\s*", r"\1", _collapse(text))


def _join(prefix: str, name: str) -> str:
    return f"{prefix}.{name}" if prefix else name


_DIRECTIVE = re.compile(
    rb"^[ \t]*#[ \t]*(if|elif|else|endif|region|endregion|pragma|nullable|define|undef|warning|error|line)\b[^\r\n]*",
    re.MULTILINE,
)


def _error_count(root: Node) -> int:
    """ERROR and MISSING nodes, visiting only subtrees that contain one."""
    count, stack = 0, [root]
    while stack:
        node = stack.pop()
        if node.type == "ERROR" or node.is_missing:
            count += 1
        stack.extend(c for c in node.children if c.has_error or c.is_missing)
    return count


class _Extractor:
    def __init__(self, origin: Literal["project", "library"], package: str | None):
        self.origin = origin
        self.package = package
        self.symbols: list[Symbol] = []
        self.call_sites: list[CallSite] = []
        self.usings: dict[str, list[str]] = {}
        self.files_with_errors: list[str] = []
        self._by_id: dict[str, Symbol] = {}
        self._call_ids: set[str] = set()
        self._handlers: dict[tuple[int, int], Symbol] = {}  # lambda node span -> its handler symbol
        # set per file
        self.path = ""
        self.src = b""
        self._top_level: Symbol | None = None

    # ---- traversal -------------------------------------------------------------------------

    def add_file(self, path: str, source: bytes, parser: Parser) -> None:
        root = parser.parse(source).root_node
        if root.has_error and _DIRECTIVE.search(source):
            # tree-sitter can't parse an #if inside an expression (typeof(T)\n#if X\n.GetTypeInfo()\n#endif).
            # Parse again with directive lines blanked: both branches stay, offsets and lines don't move.
            blanked = _DIRECTIVE.sub(lambda m: b" " * len(m.group()), source)
            retry = parser.parse(blanked).root_node
            if _error_count(retry) < _error_count(root):
                root, source = retry, blanked
        self.path, self.src, self._top_level, self._handlers = path, source, None, {}
        self.usings[path] = []
        if root.has_error:
            self.files_with_errors.append(path)

        # `namespace N;` applies to the declarations after it, which are its siblings.
        items: list[tuple[Node, _Scope]] = []
        scope = _Scope(namespace="")
        for child in root.named_children:
            items.append((child, scope))
            if child.type == "file_scoped_namespace_declaration":
                scope = _Scope(namespace=self._text(child.child_by_field_name("name")))

        # Iterative pre-order walk: deep expression trees can't hit Python's recursion limit.
        stack = list(reversed(items))
        while stack:
            node, scope = stack.pop()
            if node.type in _SKIP:
                continue
            inner = self._enter(node, scope)
            stack.extend((child, inner) for child in reversed(node.named_children))

    def _enter(self, node: Node, scope: _Scope) -> _Scope:
        """Record what `node` declares or calls; return the scope its children are visited in."""
        t = node.type
        if t in ("namespace_declaration", "file_scoped_namespace_declaration"):
            name = self._text(node.child_by_field_name("name"))
            return replace(scope, namespace=_join(scope.namespace, name))
        if t in _TYPE_KINDS:
            sym = self._type_symbol(node, scope)
            return replace(scope, type_sym=sym, owner=sym)
        if t in _FUNCTION_KINDS:
            return replace(scope, owner=self._function_symbol(node, scope))
        if t == "global_statement":
            return replace(scope, owner=self._top_level_symbol(node))
        if t in _LAMBDAS:  # a handler lambda passed to app.MapGet(...) owns the calls inside it
            handler = self._handlers.get((node.start_byte, node.end_byte))
            return replace(scope, owner=handler) if handler is not None else scope
        if t == "invocation_expression" and self._text(node.child_by_field_name("function")) == "nameof":
            return replace(scope, owner=None)  # compile-time: nothing inside is a call or a reference
        if t in _CALLS:
            self._call(node, scope)
        elif t == "argument":
            self._reference(node.named_children[-1] if node.named_children else None, scope)
        elif t == "assignment_expression":
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is not None and right is not None:
                operator = self.src[left.end_byte:right.start_byte].decode("utf-8", errors="replace").strip()
                if operator in ("=", "+="):  # handler = OnTick; button.Click += OnClick;
                    self._reference(right, scope)
        elif t == "variable_declarator":
            self._reference(self._initializer(node), scope)  # Func<int> f = Compute;
        elif t == "variable_declaration":
            self._variables(node, scope)
        elif t == "property_declaration" and scope.type_sym is not None and scope.owner is scope.type_sym:
            name = self._text(node.child_by_field_name("name"))
            scope.type_sym.fields[name] = _norm_type(self._text(node.child_by_field_name("type")))
        elif t == "using_directive":
            text = _collapse(self._text(node)).rstrip(";").strip()
            self.usings[self.path].append(re.sub(r"^(global\s+)?using\s+", "", text))
        return scope

    # ---- symbols ---------------------------------------------------------------------------

    def _type_symbol(self, node: Node, scope: _Scope) -> Symbol:
        name = self._text(node.child_by_field_name("name"))
        type_params = self._child_of_type(node, "type_parameter_list")
        display = name + (_norm_type(self._text(type_params)) if type_params else "")
        parent = scope.type_sym.id if scope.type_sym else scope.namespace
        sym_id = _join(parent, display)

        bases: list[str] = []
        base_list = self._child_of_type(node, "base_list")
        for base in base_list.named_children if base_list else []:
            if base.type == "primary_constructor_base_type":  # record R(int X) : Base(X)
                base = base.child_by_field_name("type")
            if base is not None:
                bases.append(_norm_type(self._text(base)))
        primary_ctor = self._parameters(self._child_of_type(node, "parameter_list"))

        existing = self._by_id.get(sym_id)
        if existing is not None and existing.kind in ("class", "interface") and "partial" in self._modifiers(node):
            existing.bases.extend(b for b in bases if b not in existing.bases)
            existing.parameters.update(primary_ctor)
            return existing

        return self._add(Symbol(
            id=sym_id,
            name=name,
            kind=_TYPE_KINDS[node.type],
            signature=self._signature(node),
            location=self._location(node),
            origin=self.origin,
            package=self.package,
            container_id=scope.type_sym.id if scope.type_sym else None,
            parameters=primary_ctor,
            bases=bases,
        ))

    def _function_symbol(self, node: Node, scope: _Scope) -> Symbol:
        kind = _FUNCTION_KINDS[node.type]
        name = self._text(node.child_by_field_name("name"))
        params = self._parameters(node.child_by_field_name("parameters"))
        param_types = ",".join(params.values())

        if kind == "constructor":
            member = ".cctor" if "static" in self._modifiers(node) else ".ctor"
            returns = None
        else:
            type_params = self._child_of_type(node, "type_parameter_list")
            member = name + (_norm_type(self._text(type_params)) if type_params else "")
            explicit = self._child_of_type(node, "explicit_interface_specifier")  # void IDisposable.Dispose()
            if explicit is not None:
                member = _collapse(self._text(explicit)).rstrip(". ") + "." + member
            returns = node.child_by_field_name("returns") or node.child_by_field_name("type")

        parent_fn = scope.owner if kind == "function" and scope.owner is not None else None
        if parent_fn is not None:
            parent = parent_fn.id  # a local function lives inside its method
        else:
            parent = scope.type_sym.id if scope.type_sym else scope.namespace

        return self._add(Symbol(
            id=f"{_join(parent, member)}({param_types})",
            name=name,
            kind=kind,
            signature=self._signature(node),
            location=self._location(node),
            origin=self.origin,
            package=self.package,
            container_id=scope.type_sym.id if scope.type_sym else None,
            parent_id=parent_fn.id if parent_fn is not None else None,
            return_type=_norm_type(self._text(returns)) if returns is not None else None,
            parameters=params,
        ))

    def _top_level_symbol(self, node: Node) -> Symbol:
        if self._top_level is None:
            self._top_level = self._add(Symbol(
                id=_TOP_LEVEL_ID,
                name="<Main>$",
                kind="function",
                signature=f"top-level statements in {self.path}",
                location=self._location(node),
                origin=self.origin,
                package=self.package,
                parameters={"args": "string[]"},
            ))
        else:
            self._top_level.location.end_line = node.end_point.row + 1
        return self._top_level

    def _add(self, sym: Symbol) -> Symbol:
        if sym.id in self._by_id:  # overloads that differ only in ref/out, or two projects' Program
            n = 2
            while f"{sym.id}#{n}" in self._by_id:
                n += 1
            sym.id = f"{sym.id}#{n}"
        self._by_id[sym.id] = sym
        self.symbols.append(sym)
        return sym

    def _parameters(self, plist: Node | None) -> dict[str, str]:
        """name -> type, in order. A `params` parameter's type and name sit on the list itself."""
        params: dict[str, str] = {}
        if plist is None:
            return params
        pending_type: Node | None = None
        for i, child in enumerate(plist.children):
            field = plist.field_name_for_child(i)
            if child.type == "parameter":
                name, ptype = child.child_by_field_name("name"), child.child_by_field_name("type")
                if name is not None:
                    params[self._text(name)] = _norm_type(self._text(ptype)) if ptype else "?"
            elif field == "type":
                pending_type = child
            elif field == "name":
                params[self._text(child)] = _norm_type(self._text(pending_type)) if pending_type else "?"
                pending_type = None
        return params

    def _variables(self, node: Node, scope: _Scope) -> None:
        parent = node.parent.type if node.parent else ""
        if parent in ("field_declaration", "event_field_declaration"):
            target = scope.type_sym.fields if scope.type_sym else None
        elif scope.owner is not None and scope.owner.kind not in ("class", "interface"):
            target = scope.owner.locals
        else:
            return  # a local inside a field initializer's lambda: not worth tracking
        if target is None:
            return

        declared = node.child_by_field_name("type")
        for declarator in node.named_children:
            if declarator.type != "variable_declarator":
                continue
            name = declarator.child_by_field_name("name")
            if name is None:
                continue
            type_node = declared if declared is not None and declared.type != "implicit_type" else None
            if type_node is None:  # `var`: only a few initializers say the type
                init = self._initializer(declarator)
                if init is not None and init.type in ("object_creation_expression", "cast_expression"):
                    type_node = init.child_by_field_name("type")
                elif init is not None and init.type == "as_expression":
                    type_node = init.child_by_field_name("right")
                elif init is not None and init.type in _TYPED_LATER:
                    # var parser = Parser.GetDefault(): "=" marks an expression the resolver types later
                    target[self._text(name)] = "=" + _code(self._text(init))
                    continue
            if type_node is not None:
                target[self._text(name)] = _norm_type(self._text(type_node))

    # ---- call sites ------------------------------------------------------------------------

    def _call(self, node: Node, scope: _Scope) -> None:
        owner = scope.owner
        if owner is None:
            return
        if node.type == "invocation_expression":
            fn = node.child_by_field_name("function")
            receiver, name_node = self._split_callee(fn)
            name, type_args = self._name_and_type_args(name_node)
            args_node = node.child_by_field_name("arguments")
            anchor = name_node or fn
            if anchor is None:
                return
            self._record(owner, anchor, node, "call", _code(self._text(fn)), receiver, name, type_args, args_node)
            if name in _MAP_METHODS and args_node is not None:
                self._handler_lambdas(name, args_node, scope)
            return
        if node.type == "object_creation_expression":
            type_node = node.child_by_field_name("type")
            callee_text = "new " + _norm_type(self._text(type_node))
            args_node = node.child_by_field_name("arguments")
        else:  # `new()`: the type comes from the declaration, `HttpClient c = new();`
            type_node = self._declared_type(node)
            callee_text = "new()"
            args_node = self._child_of_type(node, "argument_list")
        name, type_args = self._name_and_type_args(self._rightmost_name(type_node))
        self._record(owner, node, node, "new", callee_text, None, name, type_args, args_node)

    def _reference(self, expr: Node | None, scope: _Scope) -> None:
        """A bare name passed as a value may be a method group: Task.Run(Refresh), Click += OnClick."""
        if expr is None or scope.owner is None:
            return
        if expr.type == "identifier":
            receiver, name_node = None, expr
        elif expr.type == "member_access_expression":
            receiver, name_node = self._split_callee(expr)
        else:
            return
        if name_node is None or name_node.type != "identifier":
            return
        name = self._text(name_node)
        # C# methods are PascalCase; locals, parameters and fields usually aren't. The resolver drops
        # any name left over that isn't a method, so this only trims noise.
        if not name[:1].isupper():
            return
        self._record(scope.owner, name_node, expr, "ref", _code(self._text(expr)), receiver, name, [], None)

    def _record(
        self,
        owner: Symbol,
        anchor: Node,
        node: Node,
        kind: Literal["call", "new", "ref"],
        callee_text: str,
        receiver: str | None,
        name: str,
        type_args: list[str],
        args_node: Node | None,
    ) -> None:
        # Anchored at the method name, so each call in a multi-line fluent chain gets its own line.
        call_id = f"{self.path}:{anchor.start_point.row + 1}:{anchor.start_point.column + 1}"
        if call_id in self._call_ids:  # F()(): both calls start at F
            n = 2
            while f"{call_id}#{n}" in self._call_ids:
                n += 1
            call_id = f"{call_id}#{n}"
        self._call_ids.add(call_id)

        if kind == "ref":
            args = None
        else:
            args = [] if args_node is None else [
                _cap(self._text(a)) for a in args_node.named_children if a.type == "argument"
            ]
        self.call_sites.append(CallSite(
            id=call_id,
            caller_id=owner.id,
            callee_text=callee_text,
            receiver=receiver,
            location=Location(file=self.path, start_line=anchor.start_point.row + 1,
                              end_line=node.end_point.row + 1),
            name=name,
            kind=kind,
            type_args=type_args,
            args=args,
        ))

    def _handler_lambdas(self, method: str, args_node: Node, scope: _Scope) -> None:
        """app.MapGet("/ua", (IUserInfo info, string ua) => ...): each lambda becomes a symbol."""
        owner = scope.owner
        route = ""
        for arg in args_node.named_children:
            expr = arg.named_children[-1] if arg.type == "argument" and arg.named_children else None
            if expr is None:
                continue
            if expr.type in _STRINGS and not route:
                route = _collapse(self._text(expr))
            elif expr.type in _LAMBDAS and owner is not None:
                params_node = expr.child_by_field_name("parameters")
                if params_node is not None and params_node.type == "identifier":  # context => ...
                    params = {self._text(params_node): "?"}
                else:
                    params = self._parameters(params_node or self._child_of_type(expr, "parameter_list"))
                handler = self._add(Symbol(
                    id=f"{owner.id}.{method}@{expr.start_point.row + 1}",
                    name=f"{method} {route}".strip(),
                    kind="lambda",
                    signature=_cap(f"{method}({route}, {self._text(params_node)} => ...)"),
                    location=self._location(expr),
                    origin=self.origin,
                    package=self.package,
                    container_id=scope.type_sym.id if scope.type_sym else None,
                    parent_id=owner.id,
                    parameters=params,
                ))
                self._handlers[(expr.start_byte, expr.end_byte)] = handler

    def _split_callee(self, fn: Node | None) -> tuple[str | None, Node | None]:
        """`a.b.C<T>` -> ("a.b", node of C<T>); `C()` -> (None, node of C)."""
        if fn is None:
            return None, None
        if fn.type in ("identifier", "generic_name"):
            return None, fn
        name: Node | None = None
        if fn.type == "member_access_expression":
            name = fn.child_by_field_name("name")
        elif fn.type == "conditional_access_expression":  # a?.Go()
            last = fn.named_children[-1] if fn.named_children else None
            if last is not None and last.type in ("member_binding_expression", "member_access_expression"):
                name = last.child_by_field_name("name")
        if name is None:  # a delegate called through an expression: GetHandler()(x)
            return _code(self._text(fn)), None
        receiver = self.src[fn.start_byte:name.start_byte].decode("utf-8", errors="replace")
        receiver = _code(receiver).removesuffix("->").rstrip(".?")
        return (receiver or None), name

    def _name_and_type_args(self, node: Node | None) -> tuple[str, list[str]]:
        if node is None:
            return "", []
        if node.type == "generic_name":
            ident = self._child_of_type(node, "identifier")
            targs = self._child_of_type(node, "type_argument_list")
            args = [_norm_type(self._text(t)) for t in targs.named_children] if targs else []
            return self._text(ident), args
        return self._text(node), []

    def _rightmost_name(self, type_node: Node | None) -> Node | None:
        """UAParser.Parser -> Parser, global::X.Y<T> -> Y<T>, Foo? -> Foo."""
        while type_node is not None and type_node.type in ("qualified_name", "alias_qualified_name", "nullable_type"):
            field = "type" if type_node.type == "nullable_type" else "name"
            type_node = type_node.child_by_field_name(field)
        return type_node

    def _declared_type(self, node: Node) -> Node | None:
        parent = node.parent
        if parent is not None and parent.type == "equals_value_clause":
            parent = parent.parent
        if parent is not None and parent.type == "variable_declarator":
            decl = parent.parent
            if decl is not None and decl.type == "variable_declaration":
                declared = decl.child_by_field_name("type")
                if declared is not None and declared.type != "implicit_type":
                    return declared
        return None

    # ---- small helpers ---------------------------------------------------------------------

    def _text(self, node: Node | None) -> str:
        if node is None:
            return ""
        return self.src[node.start_byte:node.end_byte].decode("utf-8", errors="replace")

    def _location(self, node: Node) -> Location:
        return Location(file=self.path, start_line=node.start_point.row + 1, end_line=node.end_point.row + 1)

    def _signature(self, node: Node) -> str:
        """The declaration without attributes and body: 'public string Describe(string userAgent)'."""
        start = node.start_byte
        for child in node.children:
            if child.type != "attribute_list":
                break
            start = child.end_byte
        body = node.child_by_field_name("body")
        end = body.start_byte if body is not None else node.end_byte
        text = self.src[start:end].decode("utf-8", errors="replace")
        return _cap(text.strip().rstrip(";"))

    @staticmethod
    def _child_of_type(node: Node, type_name: str) -> Node | None:
        return next((c for c in node.named_children if c.type == type_name), None)

    def _modifiers(self, node: Node) -> list[str]:
        return [self._text(c) for c in node.children if c.type == "modifier"]

    @staticmethod
    def _initializer(declarator: Node) -> Node | None:
        name = declarator.child_by_field_name("name")
        rest = [c for c in declarator.named_children if c != name]
        init = rest[-1] if rest else None
        if init is not None and init.type == "equals_value_clause":
            init = init.named_children[-1] if init.named_children else None
        return init
