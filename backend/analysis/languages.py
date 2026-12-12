"""Which files the analysis keeps, and which language each one is in (step 2 of the pipeline: filter files).

tree-sitter-language-pack names the language from the path (an extension or a well-known file name),
or from a shebang when the file has no extension. It calls a .min.js "javascript" and obj/x.g.cs
"csharp", so the rules below decide what is noise:
- COMMON_SKIP_DIRS: dependencies checked in, editor folders, generic build output, in every language;
- LanguageRules: what one toolchain leaves behind. Its build folders are skipped only for its own files:
  `bin/` is build output for C# but usually holds scripts in a Python repo.
A language is kept when we can draw its call graph: it has a deep adapter, or the pack bundles a tags
query that marks calls (`@reference.call`), which the generic tier will read. These rules move into the
language adapters once those exist.

Detection and tags queries ship inside the wheel: nothing here downloads a parser or writes to disk.
The pack is pinned to 2.0.0: the Linux wheels of 2.1+ need glibc 2.38, newer than Vercel's.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Collection
from dataclasses import dataclass
from functools import cache
from typing import Literal

from tree_sitter_language_pack import detect_language, detect_language_from_content, get_tags_query

MAX_FILE_BYTES = 1_000_000  # a bigger source file is almost always generated

COMMON_SKIP_DIRS = frozenset({
    ".git", "node_modules", "vendor", "third_party", "dist", "out", "coverage", ".idea", ".vscode",
})


@dataclass(frozen=True)
class LanguageRules:
    skip_dirs: frozenset[str] = frozenset()   # this toolchain's build output, skipped only for its own files
    generated: re.Pattern[str] | None = None  # source files its tools write
    manifests: tuple[str, ...] = ()           # file-name endings of the non-source files its adapter reads


RULES: dict[str, LanguageRules] = {
    "csharp": LanguageRules(
        skip_dirs=frozenset({"bin", "obj", ".vs", "testresults"}),
        generated=re.compile(
            r"\.(g|g\.i|designer)\.cs$"                                 # source generators, WinForms/resx designers
            r"|modelsnapshot\.cs$|(^|/)migrations/\d{14}_[^/]*\.cs$"),  # EF Core migrations
        manifests=(".csproj", ".props"),  # PackageReference items, Directory.Packages.props: the NuGet step
    ),
    "python": LanguageRules(
        skip_dirs=frozenset({"__pycache__", ".venv", "venv", ".tox", "site-packages"}),
        generated=re.compile(r"_pb2(_grpc)?\.py$"),  # protobuf
        manifests=("pyproject.toml", "requirements.txt"),
    ),
    # wwwroot/lib: the jQuery and Bootstrap copies ASP.NET Core templates check in
    "javascript": LanguageRules(skip_dirs=frozenset({"build"}),
                                generated=re.compile(r"\.(min|bundle)\.js$|(^|/)wwwroot/lib/")),
    "typescript": LanguageRules(skip_dirs=frozenset({"build"}), generated=re.compile(r"\.d\.ts$")),
    "tsx": LanguageRules(skip_dirs=frozenset({"build"})),
    "java": LanguageRules(skip_dirs=frozenset({"target", "build", ".gradle"})),
    "go": LanguageRules(generated=re.compile(r"\.pb\.go$|zz_generated[^/]*\.go$")),
}
_NO_RULES = LanguageRules()
_MANIFESTS = [(ending, language) for language, rules in RULES.items() for ending in rules.manifests]

DEEP = frozenset({"csharp"})  # languages with a hand-written adapter


@cache
def has_call_graph(language: str) -> bool:
    """A deep adapter, or a bundled tags query that marks calls: what the generic tier needs."""
    if language in DEEP:
        return True
    try:
        query = get_tags_query(language)
    except Exception:  # a language the pack names but can't serve a query for
        return False
    return query is not None and "@reference.call" in query


@dataclass(frozen=True)
class Verdict:
    language: str | None                         # None when skipped
    role: Literal["source", "manifest"] | None   # manifest: a project file the language's adapter reads
    skip: str | None = None                      # why it was skipped, counted in RepoFiles.skipped

    @staticmethod
    def skipped(reason: str) -> Verdict:
        return Verdict(None, None, reason)


def classify(path: str, size: int, peek: Callable[[], bytes],
             languages: Collection[str] | None = None) -> Verdict:
    """Keep or skip one repo-relative path.

    `peek` returns the file's first bytes; it is called only for a file without an extension (a shebang script).
    `languages` keeps only those languages; None keeps every language we can draw a call graph for.
    """
    lower = path.lower()
    *dirs, name = lower.split("/")
    if size > MAX_FILE_BYTES:
        return Verdict.skipped("too large")
    if any(d in COMMON_SKIP_DIRS for d in dirs):
        return Verdict.skipped("dependencies or build output")

    language = next((lang for ending, lang in _MANIFESTS if name.endswith(ending)), None)
    role: Literal["source", "manifest"] = "manifest" if language is not None else "source"
    if language is None:
        language = detect_language(path)
    if language is None and "." not in name:
        language = detect_language_from_content(peek().decode("utf-8", errors="replace"))
    if language is None:
        return Verdict.skipped("not a known language")
    if languages is not None and language not in languages:
        return Verdict.skipped(f"{language} (not requested)")
    if role == "source" and not has_call_graph(language):
        return Verdict.skipped(f"{language} (no call graph)")

    rules = RULES.get(language, _NO_RULES)
    if any(d in rules.skip_dirs for d in dirs):
        return Verdict.skipped(f"{language} build output")
    if role == "source" and rules.generated is not None and rules.generated.search(lower):
        return Verdict.skipped(f"{language} generated code")
    return Verdict(language, role)
