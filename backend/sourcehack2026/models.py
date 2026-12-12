from typing import Literal
from pydantic import BaseModel

class Location(BaseModel):
    file: str                  # "src/Services/UserInfoService.cs", or a downloaded library file
    start_line: int
    end_line: int

class Symbol(BaseModel):       # something declared in code
    id: str                    # "MyApp.Services.UserInfoService.Describe(string)"
    name: str                  # "Describe"
    # function: a local function, or Program.<Main>$ for top-level statements
    # lambda: a request handler passed to app.MapGet(...) and friends
    kind: Literal["class", "interface", "method", "constructor", "function", "lambda"]
    signature: str             # "public string Describe(string userAgent)"
    location: Location
    origin: Literal["project", "library"]
    package: str | None = None # "UAParser@3.1.47" when origin == "library"
    language: str = "csharp"   # the language pack's name: "python", "typescript", "go"...
    # Type facts, read from syntax only. The resolver uses them to type a call's receiver.
    container_id: str | None = None   # the enclosing class or interface
    parent_id: str | None = None      # local function or lambda: the function it sits in
    return_type: str | None = None    # method or function: "Task<string>", for chained calls
    parameters: dict[str, str] = {}   # name -> type; on a class: its primary constructor
    bases: list[str] = []             # class or interface: ["ControllerBase", "IUserInfo"]
    fields: dict[str, str] = {}       # class: fields and properties, "_info" -> "IUserInfo"
    locals: dict[str, str] = {}       # method: "client" -> "HttpClient"; `var p = Parser.GetDefault()` -> "=Parser.GetDefault()"

class CallSite(BaseModel):     # a call exactly as written, target not known yet
    id: str                    # "src/Services/UserInfoService.cs:14:28" (file:line:column)
    caller_id: str             # the Symbol this call sits inside
    callee_text: str           # "Parser.GetDefault", "_info.Describe"
    receiver: str | None       # "_info"
    location: Location
    name: str                  # "GetDefault"; for `new`, the type: "HttpClient"
    # new: an object creation, `new HttpClient()`
    # ref: a name passed as a value where it may be a method, `Task.Run(Refresh)`; dropped if it isn't one
    kind: Literal["call", "new", "ref"] = "call"
    type_args: list[str] = []  # AddScoped<IUserInfo, UserInfoService>() -> ["IUserInfo", "UserInfoService"]
    args: list[str] | None = None  # argument texts; None for a ref, or when the adapter can't tell (generic tier)

class Extraction(BaseModel):   # what a language adapter's extract step returns
    symbols: list[Symbol]
    call_sites: list[CallSite]
    usings: dict[str, list[str]] = {}    # file -> its using directives, to qualify type names
    files_with_errors: list[str] = []    # tree-sitter recovered from syntax errors: a few calls may be missing

    @classmethod
    def merged(cls, *parts: "Extraction") -> "Extraction":  # the project plus library sources
        return cls(
            symbols=[s for p in parts for s in p.symbols],
            call_sites=[c for p in parts for c in p.call_sites],
            usings={f: u for p in parts for f, u in p.usings.items()},
            files_with_errors=[f for p in parts for f in p.files_with_errors],
        )

class Edge(BaseModel):         # our answer to "where does this call go?"
    call_site_id: str
    caller_id: str
    callee_id: str | None      # None when unresolved
    resolution: Literal["resolved", "heuristic", "unresolved"]
    reason: str                # "field _info is IUserInfo; DI maps it to UserInfoService"

class Registration(BaseModel): # a DI registration found in code
    service: str               # as written: "IUserInfo"
    implementation: str | None # "UserInfoService"; None for an instance or a factory we can't read
    service_id: str | None     # the parsed Symbols; None for a type we didn't parse
    implementation_id: str | None
    lifetime: Literal["singleton", "scoped", "transient"]
    call_site_id: str          # the AddScoped<...>() call

class PackageExpansion(BaseModel):  # what framework expansion did with one dependency
    package: str               # "UAParser"
    version: str               # "3.1.47", as the project file writes it
    status: Literal["expanded", "skipped", "failed"]
    reason: str                # "13 files; guess: the last commit before the 2021-05-26 release"
    repository: str | None = None   # "ua-parser/uap-csharp"
    commit: str | None = None       # a SHA, or a tag name
    # nuspec and tag are exact; release-date is a guess, so say so wherever this source is shown
    commit_source: Literal["nuspec", "tag", "release-date"] | None = None

class Resolution(BaseModel):   # what a language adapter's resolve step returns
    edges: list[Edge]          # one or more per call site; a ref that names no method gets none
    registrations: list[Registration]
    entry_points: dict[str, str]  # Symbol id -> "main", "controller", "minimal-api", "middleware", "hosted-service"

class ExpandedPackage(BaseModel):  # a parsed library, cached by package@version
    extraction: Extraction
    report: PackageExpansion


class Analysis(BaseModel):     # everything POST /api/analysis computes for one commit, cached by commit SHA
    repo: str                  # "owner/repo"
    commit: str
    files: int                 # files kept from the archive
    skipped: dict[str, int]    # reason -> files dropped
    languages: dict[str, int] = {}  # language -> bytes of source kept: {"csharp": 81234, "python": 4096}
    files_with_errors: list[str]  # project files tree-sitter couldn't fully parse
    extraction: Extraction     # project and library symbols together; Symbol.origin tells them apart
    resolution: Resolution
    packages: list[PackageExpansion]


class Evidence(BaseModel):     # a numbered snippet the LLM may cite
    id: str                    # "E3"
    location: Location
    text: str
    kind: Literal["code", "library-code", "unknown", "registration", "chain"] = "code"
    symbol_id: str | None = None  # the function the snippet is from

class Finding(BaseModel):      # made by a detector, never by the LLM
    rule: str                  # "expensive-object-in-scoped-service"
    severity: Literal["info", "warning", "high"]
    symbol_id: str
    message: str
    chain: list[str]           # Symbol ids from the entry point to the costly call
    evidence_ids: list[str]

class Claim(BaseModel):        # one statement in a doc
    section: Literal["description", "parameter", "usage", "exception", "risk"]
    text: str
    evidence_ids: list[str]    # restricted to this function's ids with an enum
    symbols: list[str]         # names it mentions, checked against the parsed symbols

class ExampleStep(BaseModel):  # one step of an example run
    line: int                  # the line it runs, numbered as in the evidence
    text: str
    evidence_ids: list[str]    # the evidence that holds that line

class Example(BaseModel):      # one run of the function, on inputs the LLM picks (decided 2026-12-12)
    scenario: str              # the example inputs
    steps: list[ExampleStep]   # in the order they run
    result: str                # what the run returns or changes

class DocDraft(BaseModel):     # the only schema Gemini fills in
    claims: list[Claim]
    example: Example | None = None  # draft_schema makes it required for Gemini

class FunctionDoc(BaseModel):  # what the API returns, assembled by our code
    symbol_id: str
    claims: list[Claim]        # passed every check
    unverified: list[Claim]    # failed a check: hidden in the UI, kept for debugging
    level: int = 3             # 1 "like I'm five" ... 5 "35 years in"
    evidence: list[Evidence] = []  # what the claims cite
    model: str = ""
    example: Example | None = None  # only the steps that passed the checks
    dropped_steps: list[ExampleStep] = []  # their line isn't in the evidence they cite


class SourceFile(BaseModel):  # one file at one commit, cached for building evidence
    text: str