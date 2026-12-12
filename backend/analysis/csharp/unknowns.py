"""C# adapter: which unresolved calls the "next unknown" walk stops at (analysis/explore.py).

Measured on Authnomaly (2026-12-12): of 1,560 unresolved calls in project code, ~1,400 go to types
outside the parsed code, mostly .NET itself (Guid, Task, TimeSpan) or test tooling; ~140 are things
the resolver couldn't work out. Stopping at every .NET call would bury the few that matter, so:

- "resolver": the resolver couldn't tell what is called (an untyped variable, a delegate, too many
  implementations). Always a stop: it is our own blind spot in code we did parse.
- "package": the call goes outside the parsed code, into a NuGet package we didn't expand (skipped,
  failed or over the limit). A stop: the source exists, we just don't have it.
- anything else outside the parsed code is .NET or the framework: low level, never a stop.

The reasons come from resolve.py; their wording is matched here, so keep the two in step.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from analysis.csharp.packages import matching_packages, never_expanded
from sourcehack2026.models import PackageExpansion, Symbol

# The last one is analysis/generic.py's: more than MAX_CANDIDATES functions share the name.
_RESOLVER_GAP = re.compile(r"can't tell the type|delegate|implementations|overloads fit|too many to guess")
_OUTSIDE_TYPE = re.compile(r"goes through (\S+), which is not in the parsed code|^(\S+) is not in the parsed code")
# A member inherited from a base we didn't parse: BadRequest() in a class deriving from ControllerBase.
_INHERITED = re.compile(r"^\S+ is not declared in (\S+) or its parsed bases|^(\S+) has no parsed member")
_LANGUAGE_TYPES = {"string", "object", "int", "long", "short", "byte", "sbyte", "uint", "ulong", "ushort",
                   "bool", "char", "double", "float", "decimal", "nint", "nuint", "dynamic"}
# The .NET types projects call most (seen on Authnomaly and uap-csharp). Exceptions are matched by suffix.
_DOTNET_TYPES = {
    "Guid", "Task", "ValueTask", "TimeSpan", "DateTime", "DateTimeOffset", "DateOnly", "TimeOnly", "Environment",
    "Convert", "Math", "Random", "GC", "Interlocked", "Volatile", "Monitor", "Thread", "ThreadPool", "Parallel",
    "Enumerable", "Queryable", "List", "IList", "Dictionary", "IDictionary", "HashSet", "ISet", "IEnumerable",
    "ICollection", "IReadOnlyList", "IReadOnlyCollection", "IReadOnlyDictionary", "ConcurrentDictionary",
    "ConcurrentQueue", "Queue", "Stack", "Array", "Span", "ReadOnlySpan", "Memory", "String", "Int32", "Int64",
    "Double", "Decimal", "Boolean", "Char", "Byte", "Object", "Type", "Nullable", "Lazy", "Tuple", "ValueTuple",
    "StringBuilder", "Encoding", "BitConverter", "Buffer", "Console", "Path", "File", "Directory", "Stream",
    "MemoryStream", "Uri", "Regex", "JsonSerializer", "JsonDocument", "HttpClient", "HttpMethod",
    "HttpRequestMessage", "HttpResponseMessage", "CancellationToken", "CancellationTokenSource", "Stopwatch",
    "PeriodicTimer", "Timer", "SemaphoreSlim", "Activator", "Claim", "ClaimsPrincipal", "ClaimsIdentity",
    # ASP.NET Core, EF Core, logging, configuration
    "HttpContext", "HttpRequest", "HttpResponse", "IHeaderDictionary", "IFormCollection", "IQueryCollection",
    "ILogger", "ILoggerFactory", "IConfiguration", "IConfigurationSection", "IServiceCollection",
    "IServiceProvider", "IServiceScope", "IServiceScopeFactory", "IApplicationBuilder", "WebApplication",
    "WebApplicationBuilder", "IHostEnvironment", "IWebHostEnvironment", "IOptions", "IOptionsMonitor",
    "DbContext", "DbContextOptions", "DbContextOptionsBuilder", "DbSet", "ModelBuilder", "EntityTypeBuilder", "DatabaseFacade", "IMemoryCache",
    "IDistributedCache", "IHttpClientFactory", "Results", "TypedResults", "IResult", "IActionResult",
    "ActionResult", "ControllerBase", "ProblemDetails", "RequestDelegate", "IDataProtector",
    "IDataProtectionProvider", "JsonWebTokenHandler", "SecurityTokenDescriptor", "RateLimitPartition",
    "PartitionedRateLimiter", "Controller", "BackgroundService", "IHostedService", "IMiddleware", "Hub",
    "PageModel",
}


@dataclass(frozen=True)
class Unknown:
    kind: Literal["resolver", "package"]
    points_into: list[str] = field(default_factory=list)  # packages it may be in, by the file's usings


def classify(reason: str, callee_text: str, usings: list[str], packages: list[PackageExpansion],
             bases: dict[str, list[str]] | None = None) -> Unknown | None:
    """Why the walk stops at this unresolved call, or None when it is low level.

    `bases`: class name -> the bases it declares, to tell where an inherited member comes from.
    """
    not_parsed = [p.package for p in packages if p.status != "expanded" and not never_expanded(p.package)]
    # DotNetEnv.Env.Load() names its package; otherwise the file's usings say which packages it may be in
    named = matching_packages([], callee_text, not_parsed)
    if _RESOLVER_GAP.search(reason):
        # the type is unknown, so the usings are no evidence: db.Database.Migrate() isn't Redis's because
        # the file also uses StackExchange.Redis
        return Unknown("resolver", named)
    into = named or matching_packages(usings, callee_text, not_parsed)
    match = _OUTSIDE_TYPE.search(reason)
    if match and _is_dotnet(match.group(1) or match.group(2)):
        return None
    match = _INHERITED.search(reason)
    if match and any(_is_dotnet(base) for base in (bases or {}).get(match.group(1) or match.group(2), [])):
        return None
    return Unknown("package", into) if into else None


def _is_dotnet(type_name: str) -> bool:
    if re.match(r"(global::)?(System|Microsoft)\.", type_name):  # written out: System.Text.StringBuilder
        return True
    name = re.split(r"[<.?\[]", type_name)[0]
    return name in _DOTNET_TYPES or name in _LANGUAGE_TYPES or name.endswith("Exception")


def stop_rule(usings: dict[str, list[str]], packages: list[PackageExpansion],
              symbols: list[Symbol]) -> Callable[[str, dict, dict], Unknown | None]:
    """For explore.walk: a dead end "?<call site>", its node and the edge into it -> why to stop there, or None."""
    bases = {s.name: s.bases for s in symbols if s.kind in ("class", "struct", "record", "interface") and s.bases}

    def rule(dead_end: str, node: dict, edge: dict) -> Unknown | None:
        call = edge["calls"][0]  # a dead end belongs to exactly one call site
        file = call["call_site_id"].rsplit("#", 1)[0].rsplit(":", 2)[0]
        return classify(call["reason"] or "", node.get("name", ""), usings.get(file, []), packages, bases)
    return rule
