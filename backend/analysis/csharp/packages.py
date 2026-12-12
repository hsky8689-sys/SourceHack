"""C# adapter: framework expansion (step 13 of docs/pipeline-sequence.md).

Parse the source of the NuGet packages the project's unresolved calls point into, so the resolver
can follow those calls into the library. There is no separate "assign this call to a package" step:
the library's symbols join the symbol table, and resolving again finds them.

Stopping rules (decided 2026-12-12, see CLAUDE.md):
- direct dependencies only, one level: a library's own dependencies stay unresolved;
- never the runtime or framework (System.*, Microsoft.*) or test tooling: that is where the noise is;
- only packages an unresolved call points into, at most `max_packages` (MAX_PACKAGES in .env, default 5),
  each at most MAX_PACKAGE_BYTES;
- a version is immutable, so an expanded package can be cached for as long as the code that parsed it.

The network sits behind `Sources` and the cache behind `PackageCache`; the caller passes both in
(api/sources.py and api/cache.py, or fakes in tests).
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterator, Protocol

from analysis.csharp.extract import extract
from sourcehack2026.models import ExpandedPackage, Extraction, PackageExpansion, Resolution

MAX_PACKAGES = 5  # the default; the API passes settings.MAX_PACKAGES
MAX_PACKAGE_BYTES = 5_000_000

_NEVER_EXPAND = re.compile(
    r"^(System|Microsoft|NETStandard|runtime)\."
    r"|^(xunit|nunit|mstest|moq|nsubstitute|fluentassertions|coverlet|autofixture|bogus)(\.|$)",
    re.IGNORECASE,
)
_EXACT_VERSION = re.compile(r"^\d+(\.\d+){1,3}(-[0-9A-Za-z.-]+)?$")  # not a range, a float or $(Property)
_NOT_LIBRARY_CODE = re.compile(r"(^|[._-])(tests?|benchmarks?|samples?|examples?)($|[._-])", re.IGNORECASE)
_ATTRIBUTE = re.compile(r'([\w:]+)\s*=\s*"([^"]*)"')
_GITHUB = re.compile(r"^https?://(?:www\.)?github\.com/([^/\s]+)/([^/\s#?]+?)(?:\.git)?/?$")


class RepoFilesLike(Protocol):
    files: dict[str, bytes]
    skipped: dict[str, int]


class Sources(Protocol):
    def nuspec(self, package: str, version: str) -> str | None: ...
    def published(self, package: str, version: str) -> str | None: ...  # ISO 8601
    def tags(self, owner: str, repo: str) -> list[str]: ...
    def commit_before(self, owner: str, repo: str, when: str) -> str | None: ...
    def repo_files(self, owner: str, repo: str, ref: str, max_total_bytes: int) -> RepoFilesLike | None: ...


@dataclass(frozen=True)
class PackageRef:
    name: str      # "UAParser"
    version: str   # as written: "3.1.47", "[1.0,2.0)", "$(UAParserVersion)"
    project: str   # the .csproj that references it


class PackageCache(Protocol):
    """Where expanded packages are kept between analyses (api/cache.py); keys look like "uaparser@3.1.47"."""
    def get(self, key: str) -> ExpandedPackage | None: ...
    def set(self, key: str, value: ExpandedPackage) -> None: ...


def expand_packages(
    files: dict[str, bytes], extraction: Extraction, resolution: Resolution, sources: Sources,
    cache: PackageCache | None = None, max_packages: int = MAX_PACKAGES,
) -> tuple[list[Extraction], list[PackageExpansion]]:
    """The parsed libraries to merge with the project, and what happened to every package."""
    chosen, report = pick_packages(list_packages(files), extraction, resolution, max_packages)
    libraries: list[Extraction] = []
    for package in chosen:
        key = f"{package.name.lower()}@{package.version.lower()}"
        cached = cache.get(key) if cache is not None else None
        if cached is None:
            library, expansion = _expand(package, sources)
            if library is not None and cache is not None:  # failures aren't cached: a rate limit passes
                cache.set(key, ExpandedPackage(extraction=library, report=expansion))
        else:
            library, expansion = cached.extraction, cached.report
        report.append(expansion)
        if library is not None:
            libraries.append(library)
    order = {"expanded": 0, "failed": 1, "skipped": 2}
    return libraries, sorted(report, key=lambda e: order[e.status])


# ---- which packages ------------------------------------------------------------------------

def list_packages(files: dict[str, bytes]) -> list[PackageRef]:
    """PackageReference items of every .csproj; versions may come from Directory.Packages.props."""
    central: dict[str, str] = {}
    for path, data in files.items():
        if path.lower().endswith("directory.packages.props"):
            for attrs, body in _elements(data, "PackageVersion"):
                if "Include" in attrs:
                    central[attrs["Include"].lower()] = attrs.get("Version") or _child(body, "Version")
    packages: list[PackageRef] = []
    seen: set[str] = set()
    for path, data in sorted(files.items()):
        if not path.lower().endswith(".csproj"):
            continue
        for attrs, body in _elements(data, "PackageReference"):
            name = attrs.get("Include", "").strip()
            if not name or name.lower() in seen:
                continue
            version = (attrs.get("Version") or attrs.get("VersionOverride") or _child(body, "Version")
                       or central.get(name.lower(), ""))
            seen.add(name.lower())
            packages.append(PackageRef(name=name, version=version.strip(), project=path))
    return packages


def pick_packages(
    packages: list[PackageRef], extraction: Extraction, resolution: Resolution, max_packages: int = MAX_PACKAGES,
) -> tuple[list[PackageRef], list[PackageExpansion]]:
    """The packages worth downloading, and a `skipped` report for the others."""
    sites = {c.id: c for c in extraction.call_sites}
    hits: Counter[str] = Counter()  # package -> unresolved calls that may point into it
    for edge in resolution.edges:
        site = sites.get(edge.call_site_id)
        if edge.resolution != "unresolved" or site is None:
            continue
        for name in matching_packages(extraction.usings.get(site.location.file, []), site.callee_text,
                                      [p.name for p in packages]):
            hits[name.lower()] += 1

    chosen: list[PackageRef] = []
    skipped: list[PackageExpansion] = []
    for package in sorted(packages, key=lambda p: -hits[p.name.lower()]):
        if _NEVER_EXPAND.search(package.name):
            reason = "framework or test tooling: never expanded"
        elif not hits[package.name.lower()]:
            reason = "no unresolved call points into it"
        elif not _EXACT_VERSION.match(package.version):
            reason = f"version {package.version or '(none)'!r} is not an exact version"
        elif len(chosen) >= max_packages:
            reason = f"over the limit of {max_packages} package{'s' * (max_packages != 1)}"
        else:
            chosen.append(package)
            continue
        skipped.append(PackageExpansion(package=package.name, version=package.version, status="skipped", reason=reason))
    return chosen, skipped


def matching_packages(usings: list[str], callee_text: str, package_names: list[str]) -> list[str]:
    """Packages an unresolved call may point into: by the namespaces in scope at the call, or by the call
    itself (DotNetEnv.Env.Load() needs no using). Only "may": a file's usings cover all its calls."""
    names = [_namespace(u) for u in usings] + [callee_text.lower()]
    return [package for package in package_names
            if any(n == (key := package.lower()) or n.startswith(key + ".") or key.startswith(n + ".")
                   for n in names if n)]


def never_expanded(package: str) -> bool:
    """The runtime, the framework and test tooling."""
    return bool(_NEVER_EXPAND.search(package))


# ---- where the source is -------------------------------------------------------------------

def find_source(package: str, version: str, sources: Sources) -> tuple[str, str, str, str, str] | str:
    """(owner, repo, ref, how, note) for the package's source at this version, or why there is none.

    The commit, in order: named in the nuspec, a git tag ending in the version, the last commit
    before the release was published. The last one is a guess and is labelled as one.
    """
    nuspec = sources.nuspec(package, version)
    if nuspec is None:
        return "not found on nuget.org"
    repository = next((attrs for attrs, _ in _elements(nuspec.encode(), "repository")), {})
    url = repository.get("url") or _child(nuspec, "projectUrl")
    match = _GITHUB.match(url.strip())
    if match is None:
        return f"source is not on GitHub ({url or 'no repository link'})"
    owner, repo = match.groups()

    if repository.get("commit"):
        return owner, repo, repository["commit"], "nuspec", "commit named in the package metadata"
    tag_pattern = re.compile(rf"(^|[^0-9.]){re.escape(version)}$", re.IGNORECASE)
    tag = next((t for t in sources.tags(owner, repo) if tag_pattern.search(t)), None)
    if tag is not None:
        return owner, repo, tag, "tag", f"git tag {tag}"
    published = sources.published(package, version)
    if published:
        when = datetime.fromisoformat(published.replace("Z", "+00:00")).astimezone(timezone.utc)
        if when.year > 1900:  # nuget.org reports unlisted packages as published in 1900
            sha = sources.commit_before(owner, repo, when.strftime("%Y-%m-%dT%H:%M:%SZ"))
            if sha:
                return owner, repo, sha, "release-date", f"guess: the last commit before the {when:%Y-%m-%d} release"
    return "no commit matches this version (no commit in the metadata, no tag, no release date)"


def _expand(package: PackageRef, sources: Sources) -> tuple[Extraction | None, PackageExpansion]:
    def failed(reason: str, **where: str) -> tuple[None, PackageExpansion]:
        return None, PackageExpansion(package=package.name, version=package.version, status="failed",
                                      reason=reason, **where)

    found = find_source(package.name, package.version, sources)
    if isinstance(found, str):
        return failed(found)
    owner, repo, ref, how, note = found
    where = {"repository": f"{owner}/{repo}", "commit": ref, "commit_source": how}
    downloaded = sources.repo_files(owner, repo, ref, MAX_PACKAGE_BYTES)
    if downloaded is None:
        return failed("couldn't download the source from GitHub", **where)
    if downloaded.skipped.get("over the total size limit"):
        return failed(f"source over {MAX_PACKAGE_BYTES // 1_000_000} MB: too large to expand", **where)

    code = {path: data for path, data in downloaded.files.items()
            if path.endswith(".cs") and not any(_NOT_LIBRARY_CODE.search(d) for d in path.split("/")[:-1])}
    library = extract(code, origin="library", package=f"{package.name}@{package.version}")
    return library, PackageExpansion(package=package.name, version=package.version, status="expanded",
                                     reason=f"{len(code)} source file{'s' * (len(code) != 1)}; {note}", **where)


# ---- small helpers -------------------------------------------------------------------------

def _elements(data: bytes, tag: str) -> Iterator[tuple[dict[str, str], str]]:
    """(attributes, inner text) of each <tag>. A regex, not an XML parser: project files are untrusted."""
    text = data.decode("utf-8-sig", errors="replace")
    for match in re.finditer(rf"<{tag}\b([^>]*?)(?:/>|>(.*?)</{tag}\s*>)", text, re.DOTALL):
        yield dict(_ATTRIBUTE.findall(match.group(1))), match.group(2) or ""


def _child(body: str, tag: str) -> str:
    match = re.search(rf"<{tag}>\s*([^<]*?)\s*</{tag}>", body)
    return match.group(1) if match else ""


def _namespace(using: str) -> str:
    """'static System.Math' -> 'system.math', 'Yaml = YamlDotNet.Core' -> 'yamldotnet.core'."""
    return using.split("=")[-1].removeprefix("static ").strip().lower()
