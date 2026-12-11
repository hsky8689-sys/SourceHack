# Repo wikis guess the edges you compute

At least nine products already turn a GitHub repository into AI-written documentation. Cognition's DeepWiki and Google's Code Wiki lead them. None of the tools found combines four things: per-function docs, a computed per-function call pipeline, a confidence label on every edge, and a mode that follows calls into library source. This project plans exactly that combination, plus deterministic bug detectors. The incumbents' weakest output is the one users see first, the diagram. GitDiagram, Windsurf Codemaps and LangChain OpenWiki have an LLM write it, and DeepWiki and Code Wiki do not say how theirs are made. Practitioners caught DeepWiki omitting core LLVM passes, mistaking an incidental BUCK file for LibreOffice's build system, and recommending an unreleased extension as the main install path. Benchmarks agree with these reports. The best system on CodeWikiBench meets about 69% of documentation rubric requirements, and about 53–56% for C/C++. The RepoAgent authors found that LLMs alone cannot recover who calls a function, which directly supports this project's rule that code computes the graph. Precise static tools (Sourcegraph SCIP, CodeQL, NDepend, Rider) compute edges well, but they need a build, a .NET SDK or a paid seat, and they explain nothing. The demo can honestly claim labeled computed edges, a NuGet-to-source framework mode that no tool found offers, and a UAParser detector that no common analyzer matches. Two claims must change before recording. UAParser's `master` branch has cached the default parser since April 2026, and the real cost is about 40 ms of CPU and allocation per construction, not a memory leak. The captive-dependency bug is already caught at startup in Development. A free path of about four hours (Karpathy, 3Blue1Brown, Anthropic, the Gemini docs, Hamel Husain, Simon Willison, the tree-sitter docs and Aider) covers how the models work, pipeline design, its failure modes, and the parsing side. A two-hour cut is given for tonight.

## Nine repo-wiki products write prose, and their diagrams are guessed

Most competitors are repo-to-wiki generators. They produce module- or architecture-level prose plus diagrams, not per-function documentation. Across tools, the diagram is the least grounded artifact: GitDiagram never reads code, OpenWiki validates only diagram syntax, and neither Cognition nor Google publishes how DeepWiki or Code Wiki derive their edges.

### LLM-first wiki tools and where they broke

| Tool (status, Dec 2026) | How it builds docs and diagrams | Granularity | Documented failures |
|---|---|---|---|
| **DeepWiki** (Cognition; free for public repos since Apr 2025; private repos need Devin) | LLM wiki built from the repo's own code only, with architecture diagrams and links to source. `.devin/wiki.json` steers which pages are made, capped at 30 pages ([Devin docs](https://docs.devin.ai/work-with-devin/deepwiki); [HN launch thread](https://news.ycombinator.com/item?id=43796308)). | Pages and modules | Wrong LLVM pipeline; Buck misread as the build system; confident errors where names drift from behavior ([HN, Aug 2025](https://news.ycombinator.com/item?id=45002092)). Invented an install method from work-in-progress code ([blopker.com](https://blopker.com/writing/12-deepwiki/)). Diagram method unpublished. |
| **Google Code Wiki** (public preview since 13 Nov 2025; no pricing) | Gemini scans the whole repo, regenerates after each change, and draws architecture, class and sequence diagrams. Sections link to files ([Google Developers Blog](https://developers.googleblog.com/en/introducing-code-wiki-accelerating-your-code-understanding/)). It rebuilds Mutable.ai's acquired Auto Wiki ([The Register](https://tollbit.theregister.com/2025/11/17/google_previews_code_wiki/)). | Pages, classes | A half-right ASP.NET Core answer, a missed end-of-life notice for Vue 2, pages that change from day to day ([The Register](https://tollbit.theregister.com/2025/11/17/google_previews_code_wiki/)). Diagram method unpublished. |
| **GitDiagram** (open source, active) | Sends only the file tree and README to Claude 3.5 Sonnet, which writes Mermaid ([HN Show HN](https://news.ycombinator.com/item?id=42521769)). | Repo architecture | Drew a false link and missed a real dependency. Hit its 200k-token limit on Linux, llvm-project and nixpkgs; Rails never finished ([HN Show HN](https://news.ycombinator.com/item?id=42521769)). |
| **Windsurf Codemaps** (Cognition, Nov 2025) | SWE-1.5 or Claude Sonnet 4.5 generates the map, and nodes jump to code ([Cognition](https://cognition.com/blog/codemaps)). | Task-focused traces | No public accuracy evaluation found. |
| **LangChain OpenWiki** (MIT, Jul 2026) | An agent writes the wiki into the repo. Each claim stores a line-range pointer and an evidence version, and changed evidence flags the claim as stale ([OpenWiki README](https://raw.githubusercontent.com/langchain-ai/openwiki/main/README.md)). | Pages with grounded claims | Mermaid is agent-written and only syntax-checked; no static analysis ([README](https://raw.githubusercontent.com/langchain-ai/openwiki/main/README.md)). A wiki alone helps agents much less than wiki plus source ([WikiBench](https://langchain.com/blog/evaluating-openwiki-with-wikibench)). |
| **deepwiki-open, OpenDeepWiki** (self-hosted clones) | Bring your own model, such as Gemini, OpenAI or Ollama ([repowise comparison](https://repowise.dev/blog/comparisons/deepwiki-alternatives)). | Pages | 50.05% and 47.13% on CodeWikiBench ([CodeWiki paper](https://arxiv.org/html/2510.24428v5)). Errors on very large repos. |
| **CodeBoarding** (MIT, about 2.7k stars) | LSP-based static analysis extracts the relationships, and an LLM names and describes the components. Covers 11 languages including C# ([GitHub](https://github.com/CodeBoarding/CodeBoarding)). | Architecture components | Kotlin-to-Java calls not drawn; C++ updates can keep stale relations; telemetry on by default ([GitHub](https://github.com/CodeBoarding/CodeBoarding)). |
| **repowise** (AGPL; Pro $15/month; vendor claims) | Parses 31 languages into ASTs and a dependency graph. Most pages render with no model ([repowise](https://repowise.dev/blog/comparisons/deepwiki-alternatives)). | Files, modules, health signals | No independent evaluation. |
| **Swimm** (commercial; vendor claims) | Static analysis finds flows, and an LLM writes on top. Aimed at COBOL and other legacy code ([Swimm blog](https://swimm.io/blog/how-swimm-uses-static-analysis-to-generate-quality-code-documentation)). | Business rules | Vendor benchmarks only. |

Three patterns run through the failure reports.

The first is reachability. DeepWiki presented an unpublished VS Code extension as the main install method ([blopker.com](https://blopker.com/writing/12-deepwiki/)). It read a BUCK file, which exists only to publish the Java API to Maven, as LibreOffice's build system. On LLVM, the user who found the wrong pipeline suspected that it summarizes the largest files rather than the real pass sequence ([HN, Aug 2025](https://news.ycombinator.com/item?id=45002092)). A call graph rooted at real entry points and DI registrations counters this class of error directly, because dead or incidental code has no incoming edges.

The second is scale. Whole-repo prompting breaks on big codebases: GitDiagram hits token ceilings, deepwiki-open errors on large repos, and one DeepWiki run went more than ten minutes on an undocumented repo without producing anything ([HN, Aug 2025](https://news.ycombinator.com/item?id=45002092)).

The third is silence about confidence. Code Wiki's only uncertainty signal is a page-wide disclaimer, "Gemini can make mistakes, so double-check it." ([The Register](https://tollbit.theregister.com/2025/11/17/google_previews_code_wiki/)). A user in DeepWiki's launch thread asked for per-passage ratings so that a specific wrong chunk could be flagged ([HN launch thread](https://news.ycombinator.com/item?id=43796308)).

Benchmarks put numbers on the anecdotes. On CodeWikiBench (rubrics derived from official docs, three LLM judges), the research system CodeWiki scored **68.79%** and DeepWiki **64.06%**. On C/C++ the two scored **53.24% and 56.39%**, and the authors trace the drop to whole-repo prompting and to the difficulty of systems languages ([CodeWiki paper](https://arxiv.org/html/2510.24428v5)). The rubrics themselves are only about 71–74% reliable. DocAgent measured how many repo entities named in a generated docstring actually exist. Plain chat prompting scored **61.10%**, so roughly two in five named entities were invented, against **95.74%** for DocAgent's graph-guided agents ([DocAgent paper](https://arxiv.org/html/2504.08725v2)). Kang, Milliken and Yoo found demonstrably inaccurate statements in about a fifth of the comments written by the best LLM they tested ([arXiv 2406.14836](https://arxiv.org/abs/2406.14836)). No independent hallucination rate exists for DeepWiki or Code Wiki diagrams specifically.

There are also failures beyond accuracy. DeepWiki includes public projects by default with no opt-in. One maintainer was removed only after a legally worded objection, and search engines index the generated pages, which spreads the errors ([blopker.com](https://blopker.com/writing/12-deepwiki/)). Another maintainer lost about an hour to an AI-generated bug report built from DeepWiki content ([HN, Aug 2025](https://news.ycombinator.com/item?id=45002092)). A vendor spot check in October 2026 found DeepWiki's flask and gin wikis 33 and 29 commits behind HEAD, against 0–1 for Code Wiki ([repowise, vendor](https://repowise.dev/blog/comparisons/deepwiki-alternatives)).

### Review bots and research prototypes compute graphs, then hide them

Greptile parses every file into a graph of functions, classes, calls, imports and variable use ([Greptile docs](https://www.greptile.com/docs/how-greptile-works/graph-based-codebase-context)). CodeRabbit maps symbol definitions and references plus files that change together ([CodeRabbit docs](https://docs.coderabbit.ai/integrations/code-graph-analysis), search summary). Both use the graph only as hidden context for pull-request review, never as documentation, and their bug finding is limited to the diff.

The rest of the commercial field has moved away from this niche. Sourcegraph's Cody became Enterprise-only in July 2025 ([Sourcegraph](https://sourcegraph.com/blog/changes-to-cody-free-pro-and-enterprise-starter-plans)). GitHub Copilot Spaces explains code from attached context and warns that out-of-date context gives inaccurate answers ([GitHub docs](https://docs.github.com/en/copilot/concepts/spaces)). Mintlify Autopilot updates product docs from merged diffs ([Mintlify](https://mintlify.com/blog/autopilot)). Potpie pivoted from a Neo4j code knowledge graph to a context graph for agents ([Potpie README](https://raw.githubusercontent.com/potpie-ai/potpie/HEAD/README.md)).

The academic systems are architecturally closest to this project. **RepoAgent** (EMNLP 2024 demo) uses Jedi to compute caller and callee references and documents functions bottom-up in topological order. Each function gets its purpose, parameters, usage notes on possible logic errors, and examples. Human raters preferred its docs over the human-written ones 70% of the time on Transformers and 91.33% on LlamaIndex ([RepoAgent](https://arxiv.org/html/2402.16667v1)). Its key finding for this project is that LLM-only generation recovered some callees and **no callers**, and recall fell as context grew. That is why the authors used Jedi, and it is a citable justification for "code computes the graph" ([RepoAgent](https://arxiv.org/html/2402.16667v1)).

**DocAgent** (Meta, ACL 2025) runs Reader, Searcher, Writer and Verifier agents over an AST dependency graph, and its ablation confirms that topological order matters ([DocAgent](https://arxiv.org/abs/2504.08725)). Both RepoAgent and DocAgent are Python-only, and both use the graph to order and feed the LLM, not as output.

The research **CodeWiki** builds a tree-sitter dependency graph over seven languages including C#, but only to split the repo into modules. Its architecture and data-flow diagrams are written by the LLM ([CodeWiki paper](https://arxiv.org/html/2510.24428v5)).

### Precise static tools need a build, a paid seat or Windows, and explain nothing

| Tool | How calls are resolved | Setup and cost | Limit that matters here |
|---|---|---|---|
| Sourcegraph precise navigation (SCIP; `scip-dotnet` for C#) | Compiler indexers (Roslyn for C#) match symbols by identity | Enterprise plans only. The C# indexer needs .NET 8 and a buildable solution ([Sourcegraph](https://sourcegraph.com/docs/code-navigation/precise-code-navigation); [scip-dotnet](https://github.com/sourcegraph/scip-dotnet)) | Follows into dependencies only when both repos are indexed at matching versions. Navigation, not documentation. |
| GitHub code navigation; Sourcegraph search-based | tree-sitter name matching | Free, no configuration ([GitHub Docs](https://docs.github.com/en/repositories/working-with-files/using-files/navigating-code-on-github)) | Matches unrelated same-named symbols and misses dynamic usages ([Sourcegraph](https://sourcegraph.com/docs/code-navigation)). GitHub stays inside one repo of under 100,000 files. The stack-graphs repo was archived in Sep 2025 ([GitHub](https://github.com/github/stack-graphs)). |
| CodeQL (C#) | Runtime targets, including virtual dispatch, delegates and some reflection ([CodeQL](https://codeql.github.com/codeql-standard-libraries/csharp/semmle/code/csharp/exprs/Call.qll/predicate.Call$Call$getARuntimeTarget.0.html)) | A build, or build-mode none with NuGet restore | Can use only one version of a package, which can drop call targets ([GitHub Docs](https://docs.github.com/en/code-security/reference/code-scanning/codeql/build-options-for-compiled-languages)). |
| NDepend | Caller and callee graphs from compiled assemblies, backed by CQLinq queries | Developer edition is a per-machine, Windows-only seat ([NDepend](https://www.ndepend.com/Purchase.aspx)) | Excludes third-party code by default. Shows framework assemblies as clusters, not their internals ([NDepend docs](https://www.ndepend.com/docs/visual-studio-dependency-graph)). |
| Rider / ReSharper Call Tracking | IDE semantic model | Paid IDE | Go-to on a MediatR `Send` stops at `IMediator`; reaching the handler needs plugins ([JetBrains support](https://intellij-support.jetbrains.com/hc/en-us/community/posts/360006496240/comments/360000934319)). |
| Visual Studio Code Map | Compiler | Creating maps requires VS Enterprise ([Microsoft Learn](https://learn.microsoft.com/visualstudio/modeling/map-dependencies-across-your-solutions)) | IDE-bound. |
| SciTools Understand | Butterfly and calls graphs, C# supported | About $100–120 per month (search snippet) ([SciTools](https://scitools.com/pricing)) | Its C# resolution behavior is undocumented. |
| Doxygen + Graphviz | Parser-based call graphs | Free | Graphs are capped by node and depth limits. A user reported missing C# calls that leave a class's scope ([doxygen-users](https://sourceforge.net/p/doxygen/mailman/message/34734381)). |
| Sourcetrail | Clang and Eclipse JDT | Original archived Dec 2021. The community fork supports C/C++ and Java only ([fork](https://github.com/petermost/Sourcetrail)) | No C#. |
| Aider repo map, code2flow, pyan, code-graph-rag, gitgalaxy | tree-sitter or AST name matching | Free | code2flow can link library calls to same-named local functions ([code2flow](https://github.com/scottrogowski/code2flow)). Aider ranks files, not functions ([repomap.py](https://raw.githubusercontent.com/Aider-AI/aider/main/aider/repomap.py)). |

These tools fall into three families. Name-based tools are free and need no setup. Compiler-based tools are precise but need a build or a seat. Stack graphs, the third family, were precise without a build, but each language needed hand-written binding rules, and GitHub has archived the project. This project's tree-sitter-plus-heuristics design sits between the first and third families.

No tool documents resolving `IFoo.Bar()` to the implementation chosen by `AddScoped<IFoo, Foo>()`. The tools that handle interfaces list every implementation through the type hierarchy instead. Research on Spring (Jasmine, ASE 2022) found that standard static analyses are unsound under dependency injection unless the framework is modeled explicitly ([Jasmine](https://weihang-wang.github.io/papers/ASE2022-Jasmine.pdf), search snippet). No equivalent study for ASP.NET Core was found.

No tool reads a nuspec to fetch library source either. NDepend excludes third-party code, GitHub stays inside one repo, and Sourcegraph needs indexes built in advance. Roslyn-based tools know only the library symbols in referenced assemblies, so in practice they see signatures, not method bodies ([Microsoft Learn](https://learn.microsoft.com/en-us/dotnet/csharp/roslyn-sdk/get-started/semantic-analysis)). Natural-language explanation is almost absent from the classic tools. The two exceptions found are Understand's local AI descriptions and code-graph-rag's natural-language-to-Cypher queries, and neither cites checked evidence.

## Four missing features define the gap, and the demo can claim three outright

Across roughly 25 tools, four features never appear together:

1. Per-function docs paired with a computed per-function call pipeline as user-visible output.
2. A resolution label on every edge.
3. A mode that follows calls into library source through package metadata.
4. Deterministic detectors whose findings live inside the docs and span files.

Each piece has partial prior art on its own. RepoAgent and DocAgent compute graphs internally. OpenWiki grounds claims in line ranges. gitgalaxy separates confident from ambiguous links, but only inside a ranking step ([gitgalaxy PR](https://github.com/squid-protocol/gitgalaxy/pull/3378)). Sourcegraph crosses repos when both have indexes. Sonar and the VS Threading analyzers flag single lines. The combination is unoccupied. That conclusion is limited by what the research searched, so say "no tool we found" on camera, not "the first".

On provenance, credit OpenWiki as prior art for claim-to-line grounding, and pitch the two differences that hold. Here, edges are computed rather than asserted by an agent, and each edge carries an explicit tier (resolved, heuristic or LLM-inferred). No product found exposes such a tier.

The detectors need the most care, because three of the four planted bugs already have mainstream detection.

| Planted bug | Existing detection | On by default? | What the demo can honestly claim |
|---|---|---|---|
| **1. UAParser `Parser` built in a scoped service** | No general rule found in Meziantou, CodeQL, NDepend or DI.Lifetime.Analyzers. The closest rules are type-specific: CA1869 for `JsonSerializerOptions` ([CA1869](https://learn.microsoft.com/en-us/dotnet/fundamentals/code-analysis/quality-rules/ca1869)), Sonar S6962 and S6420 ([S6420](https://rules.sonarsource.com/csharp/tag/azure/RSPEC-6420)). The UAParser README says to create the parser once and register it as a singleton ([uap-csharp](https://github.com/ua-parser/uap-csharp)). | Not caught by anything | The one finding no common analyzer makes, because it joins a construction site to a DI lifetime registered in another file. It depends on the UAParser version (see below), and the honest description is per-request CPU and allocation cost. |
| **2. Captive dependency** (singleton takes a scoped service) | The built-in `ValidateScopes` and `ValidateOnBuild` throw an `InvalidOperationException` when the provider is built ([Generic Host](https://learn.microsoft.com/en-us/dotnet/core/extensions/generic-host#host-builder-settings); [DI guidelines](https://learn.microsoft.com/en-us/dotnet/core/extensions/dependency-injection-guidelines#captive-dependency)). The third-party DI003 analyzer catches it at compile time ([DI003](https://georgepwall1991.github.io/DependencyInjection.Lifetime.Analyzers/rules/di003-captive-dependency/)). | **Yes, in Development only** | Found without running the app, in any environment, with the cross-file chain explained. Also covers what the runtime check skips: singleton capturing transient, and open generics ([DI overview](https://learn.microsoft.com/en-us/dotnet/core/extensions/dependency-injection/overview#scope-validation); [ValidateOnBuild](https://learn.microsoft.com/en-us/dotnet/api/microsoft.extensions.dependencyinjection.serviceprovideroptions.validateonbuild)). **Do not claim novelty.** |
| **3. `new HttpClient()` per call** | Sonar S6962 ([S6962](https://github.com/SonarSource/sonar-dotnet/blob/master/analyzers/rspec/cs/S6962.html)). HttpClient.Resilience.Analyzers is a young alternative: pre-1.0 (0.1.216), about 28.1K downloads ([NuGet](https://www.nuget.org/packages/HttpClient.Resilience.Analyzers)). | Only if you run Sonar (S6962 is in the "Sonar way" profile) | Say that Sonar catches it too. What this project adds is the in-context explanation. The detector must accept a static or singleton client that sets `PooledConnectionLifetime`, which Microsoft recommends ([HttpClient guidelines](https://learn.microsoft.com/en-us/dotnet/fundamentals/networking/http/httpclient-guidelines#recommended-use)). |
| **4. `.Result` / `.Wait()` on a request path** | VSTHRD002, MA0045 and S4462 fire inside sync methods. CA1849, MA0042, AsyncFixer02 and S6966 fire only inside async methods ([VSTHRD002](https://microsoft.github.io/vs-threading/analyzers/VSTHRD002.html); [CA1849](https://learn.microsoft.com/en-us/dotnet/fundamentals/code-analysis/quality-rules/ca1849); [S4462](https://github.com/SonarSource/sonar-dotnet/blob/master/analyzers/rspec/cs/S4462.html)). | CA1849 is off in .NET 10 and 11. MA0045 and S4462 are off by default. | Line-level detection is not new. What is new is showing the blocking call is reachable from a request endpoint through the call graph, which every listed analyzer lacks. |

Two nuances sharpen these claims.

For bug 4, ASP.NET Core has no `SynchronizationContext`, so the classic deadlock does not occur. The real damage is thread-pool starvation under load, which Microsoft says to find with a profiler, not a compiler ([Fowler, AsyncGuidance](https://github.com/davidfowl/AspNetCoreDiagnosticScenarios/blob/master/AsyncGuidance.md#warning-deadlocks); [ASP.NET Core best practices](https://learn.microsoft.com/en-us/aspnet/core/fundamentals/best-practices#avoid-blocking-calls)). The explanation the LLM generates should say starvation, not deadlock.

For bug 2, the Microsoft pages state the Development-only default for `CreateApplicationBuilder` and `CreateDefaultBuilder`, but not word for word for `WebApplicationBuilder`. Run the fixture once to confirm it fails at `builder.Build()`.

The knowledge pack can list the existing rule IDs (ValidateScopes and DI003; S6962; VSTHRD002, MA0045, CA1849), so the LLM can say "also caught by X" instead of implying a discovery.

The claims to avoid are "memory leak", "no hallucinations", "complete" or "precise" call graph, and "first tool to cite source lines".

## Eight weak spots to fix or disclose before the demo

### Syntax-only C# resolution has a ceiling nobody has measured

Roslyn's own documentation explains the core problem: a type name's meaning depends on assembly references, imports and other files, so binding needs a full compilation ([Microsoft Learn](https://learn.microsoft.com/en-us/dotnet/csharp/roslyn-sdk/get-started/semantic-analysis)). A tags.scm `@reference.call` capture holds only the callee's name ([tree-sitter docs](https://tree-sitter.github.io/tree-sitter/4-code-navigation.html)). Receiver types, `using` context and overloads have to come from custom queries.

The biggest source of misattribution is extension methods. `services.AddScoped`, `app.MapGet` and `x.Where` look like instance calls but resolve to static methods in imported namespaces, and ASP.NET Core and EF Core are built largely from them. The same problem, in smaller amounts, comes from:

- `var` locals assigned from method calls
- overloads, generics, lambdas, delegates and events
- lazy LINQ, which EF Core translates to SQL so the lambdas never run as .NET code
- reflection
- source-generated code, which is not in the GitHub zipball at all

DI resolution breaks on factory lambdas, on registration helpers such as `services.AddMyLibrary()`, on assembly scanning (Scrutor, MediatR), on keyed services and on conditional registrations ([Microsoft Learn: DI](https://learn.microsoft.com/en-us/dotnet/core/extensions/dependency-injection)). Controllers and minimal-API lambdas are invoked by framework routing, not by any call site in the repo. Without synthetic endpoint root nodes, the graph has no request paths, and the bug-4 "reachable from GET /x" claim fails.

No published precision or recall exists for tree-sitter call resolution in C#. The nearest data point is gitgalaxy's self-benchmark, which is not peer-reviewed ([gitgalaxy PR](https://github.com/squid-protocol/gitgalaxy/pull/3378)):

- Extracting callee **names** in C# reached 89.5% precision and 97.2% recall.
- Resolving those calls to **targets** in Python, scored against pyan3, kept 96.0% precision only by accepting **30.9% recall** in the confident tier.
- Ambiguous links were wrong about 3.5 times as often as confident ones.
- One bug was fixed by trusting a link only when exactly one visible class defines the method.

For comparison, PyCG reports 99.2% precision and 69.9% recall on Python with a far richer analysis ([PyCG](https://arxiv.org/abs/2103.00587v1)). Expect high precision and low recall, keep ambiguous candidates out of the main graph, and measure the project's own numbers on the fixture.

tags.scm quality also varies by grammar. Aider had to modify the upstream files, and some grammars produce definitions with no references ([Aider](https://aider.chat/2023/10/22/repomap.html); [repomap.py](https://raw.githubusercontent.com/Aider-AI/aider/main/aider/repomap.py)). gitgalaxy found keywords captured as calls, including 612 cases of Go's `func`. Ship vetted copies of the queries with golden tests.

Roslyn is not a practical escape. Vercel Functions list no .NET runtime. Microsoft warns to run Roslyn and MSBuild only on trusted inputs, because analyzers and builds execute code ([Vercel limits](https://vercel.com/docs/functions/limitations); [Microsoft Learn](https://learn.microsoft.com/en-us/dotnet/csharp/roslyn-sdk/)). Roslyn would also not fix DI, reflection, MediatR or the missing entry points, so it is a "future work" slide at most.

### Framework mode and the UAParser finding depend on versions

Framework mode inherits four risks. A nuspec may lack a repository URL or commit, or may point to a monorepo. The library's source is parsed by the same heuristic resolver, so its edges are heuristic too. Name matching across the project/library boundary produces exactly the false links code2flow warns about, so resolve by package-qualified names. The research did not check that UAParser's nuspec carries repository metadata, so verify that before building the demo around it. Keep the LLM-inferred fallback edges visually distinct from parsed ones.

The UAParser bug needs version pinning. **UAParser 3.1.47 (26 May 2021) is still the only NuGet release.** In that version every `Parser.GetDefault()` reads the embedded `regexes.yaml` and builds every regex again ([NuGet](https://www.nuget.org/packages/UAParser); [UAParser.cs](https://github.com/ua-parser/uap-csharp/blob/master/UAParser/UAParser.cs)). Issue #73 measured **4,046 ms for 100 calls against 190 ms when reusing one instance**, which is about 39 ms per construction ([uap-csharp#73](https://github.com/ua-parser/uap-csharp/issues/73)).

On **15 April 2026**, `master` started caching the parameterless `GetDefault()` (commit #81). `GetDefault(options)` and `FromYaml(...)` still rebuild on every call ([commit history](https://github.com/ua-parser/uap-csharp/commits/master/UAParser/UAParser.cs)). Pin 3.1.47 in the fixture's `.csproj` and make the finding state the version, or plant `GetDefault(new ParserOptions{...})`, which is expensive even on `master`.

The cost is CPU and garbage-collection churn, not a leak. No leak report exists, and a real leak would need the parser to be held in memory by something long-lived, such as the root container capturing a disposable transient, which is a separate anti-pattern ([DI guidelines](https://learn.microsoft.com/en-us/dotnet/core/extensions/dependency-injection-guidelines#disposable-transient-services-captured-by-container)). Change the "memory leak" wording in CLAUDE.md. Microsoft's own guidance names transient-service initialization as a hot path to keep fast, which gives the finding an authoritative anchor ([ASP.NET Core best practices](https://learn.microsoft.com/en-us/aspnet/core/fundamentals/best-practices#keep-common-code-paths-fast)).

### Gemini guarantees valid JSON, not true JSON, and code-checked citations prove less than they seem

The Interactions API has been GA since June 2026, and `generateContent` is now legacy ([Interactions overview](https://aistudio.google.com/docs/interactions-overview)). Requests are **stateful by default**, with retention of one day on the free tier, so pass `store=false` for stateless calls that carry repository code. `system_instruction` and `generation_config` are not carried between turns. Explicit caching is not yet available; implicit caching works.

Structured output is guaranteed to be syntactically valid JSON, but values can still be wrong. Several schema keywords are **silently stripped**: `minLength`, `maxLength`, `minProperties`, `maxProperties`, `uniqueItems` and `contains`. `minItems`, `maxItems`, `enum`, `required` and numeric bounds are enforced. Very large or deeply nested schemas fail with `400 INVALID_ARGUMENT` ([structured output](https://aistudio.google.com/docs/structured-output)). This has four consequences:

- Pydantic `max_length` constraints are checked only in your own `model_validate_json`, so a violation becomes an exception that needs a retry path.
- Constraining cited evidence ids with a per-request `enum` is the strongest supported guard.
- Building that enum per function rather than per repo keeps the schema under the size failure. This is an inference from the documented 400 behavior, not a tested limit.
- Rate limits apply per project, daily quotas reset at midnight Pacific, and exceeding them returns `429 RESOURCE_EXHAUSTED`, so design around waiting and retrying ([rate limits](https://aistudio.google.com/docs/rate-limits)).

Given Vercel Hobby's 300-second cap ([Vercel limits](https://vercel.com/docs/functions/limitations)), compute the graph for every function but generate LLM docs lazily, per function, with caching. "Docs for every function" on a large repo will not fit the free tier.

A citation check proves less than it appears to. Wallat et al. separate **correctness** (the cited source supports the claim) from **faithfulness** (the model actually used it), and found that up to **57%** of citations in attributed answers were not faithful ([arXiv 2412.18004](https://arxiv.org/abs/2412.18004)). An evidence-id check proves only correctness. Golden tests should therefore assert content as well as valid ids, for example "the finding names the scoped `Parser` construction and cites the constructor's evidence id". Add a DocAgent-style check that every symbol named in a generated doc exists in the parsed symbol table ([DocAgent](https://arxiv.org/html/2504.08725v2)).

Prompt injection here threatens integrity rather than data. Simon Willison's lethal trifecta requires private data, untrusted content and an outbound channel ([simonwillison.net](https://simonwillison.net/2025/Jun/16/the-lethal-trifecta/)). This app's LLM has only untrusted content, so exfiltration risk is low. The real risk is a comment in an analyzed repo telling the model a function is safe, which maps to LLM01, LLM07 (Misinformation) and LLM10 (Improper Output Handling) in the OWASP Top 10 for LLM Applications 2026 ([OWASP](https://genai.owasp.org/top-10-for-llm-applications-2026/)). Deterministic detectors are the structural defense, because the LLM cannot suppress a finding that code produced.

## A four-hour free path from tokens to tags.scm

The order goes from model intuition, to pipeline vocabulary, to the exact API, to testing, to security, to parsing, so each step supplies terms the next one uses. Every link resolved on 2026-12-11. Video times are exact. Article times are word-count estimates that include page navigation, so treat them as upper bounds.

| # | Resource | Time | Watch or read exactly | Payoff for this project |
|---|---|---|---|---|
| 1 | Karpathy, [Deep Dive into LLMs like ChatGPT](https://www.youtube.com/watch?v=7xTGNNLPyMI) (2025) | 70 min | 00:07:47–00:31:09 (tokens, network I/O, internals, inference) and 01:20:32–02:07:28 (hallucinations and working memory through "jagged intelligence"). Skip the training, RL and model-landscape chapters. | Why output is sampled and varies between runs; why pasted evidence grounds the model. |
| 2 | 3Blue1Brown, [ch. 5 Transformers](https://www.youtube.com/watch?v=wjZofJX0v4M) and [ch. 6 Attention](https://www.youtube.com/watch?v=eMlx5fFNoYc) (2024) | 53 min | Both in full. [Ch. 7](https://www.youtube.com/watch?v=9-Jl0dxWQs8) (23 min) is optional. | A mechanical intuition for attention in GPT-style models. |
| 3 | Anthropic, [Building effective agents](https://www.anthropic.com/research/building-effective-agents) (2024) | 12 min | "What are agents?", "When (and when not) to use agents", the frameworks section, prompt chaining, evaluator-optimizer | Names this project a *workflow*, not an agent; supports the no-LangChain rule. |
| 4 | Gemini docs: [Interactions overview](https://aistudio.google.com/docs/interactions-overview), [Structured output](https://aistudio.google.com/docs/structured-output), [Rate limits](https://aistudio.google.com/docs/rate-limits) | 30 min | "How it works", "Best practices" and "Limitations"; "JSON schema support"; "How rate limits work" | The exact API you call tomorrow, including stripped keywords, `store=false` and 429 handling. |
| 5 | Hamel Husain, [Your AI Product Needs Evals](https://hamel.dev/blog/posts/evals/) (2024), plus five answers from the [2026 evals FAQ](https://hamel.dev/blog/posts/evals-faq/) with Shreya Shankar | 35 min | The post in full. FAQ answers: minimum viable setup; binary versus 1–5 ratings; which model to use for evals (code assertions first); trusting automated evals; ready-made metrics. Do not read the whole FAQ (over 157k characters). | Turns the fixture repo into code-checkable golden tests. |
| 6 | Simon Willison, [The lethal trifecta](https://simonwillison.net/2025/Jun/16/the-lethal-trifecta/) and [Design patterns for securing LLM agents](https://simonwillison.net/2025/Jun/13/prompt-injection-design-patterns/) (2025) | 16 min | Both in full | Why repo text is untrusted data, and why your risk is integrity. |
| 7 | tree-sitter: [Code navigation](https://tree-sitter.github.io/tree-sitter/4-code-navigation.html), [Queries](https://tree-sitter.github.io/tree-sitter/using-parsers/queries/index.html), [Playground](https://tree-sitter.github.io/tree-sitter/7-playground.html), [py-tree-sitter](https://tree-sitter.github.io/py-tree-sitter/) | 35 min | The tags.scm capture conventions; then paste a C# file into the playground and run a query | The foundation of the generic tier. |
| 8 | Aider, [Building a better repository map with tree sitter](https://aider.chat/2023/10/22/repomap.html) (2023) | 8 min | Four sections; skip "Try it out" and "Credits" | A working tags.scm-plus-networkx pipeline, and proof that upstream tags files need fixing. |

Summed, the core path is about **4 hours 20 minutes**. The article estimates are inflated, so expect closer to four hours.

**If you only have two hours tonight**, do these, in this order:

1. Gemini docs (row 4)
2. tree-sitter (row 7)
3. Karpathy's 01:20:32–01:41:46 hallucination chapter
4. the trifecta post
5. three FAQ answers: minimum viable setup, binary ratings, code assertions
6. Aider (row 8)

That is about 110 minutes, weighted toward the API and parser you touch first. If you have an hour less than the full path, the lighter Karpathy talk [Intro to Large Language Models](https://www.youtube.com/watch?v=zjkBMFhNj_g) can replace row 1: watch 00:00:20–00:17:52 and 00:45:43–00:58:37 for about 31 minutes. It includes a prompt-injection segment, but its 2023 tool-use and "LLM OS" parts have dated.

A second tier of about two hours deepens the failure-mode side:

- OpenAI's [Why language models hallucinate](https://openai.com/index/why-language-models-hallucinate/) (15–20 min). The paper argues that training and evaluation reward guessing over admitting uncertainty ([arXiv 2509.04664](https://arxiv.org/abs/2509.04664)).
- The [Wallat et al.](https://arxiv.org/abs/2412.18004) abstract (2 min), the source of the correctness-versus-faithfulness distinction above.
- Sam Rose's interactive [prompt caching essay](https://ngrok.com/blog/prompt-caching) (35 min). Simon Willison [rates it](https://simonwillison.net/2025/Dec/19/sam-rose-llms/) among the clearest introductions to LLM internals.
- GitHub's [stack graphs post](https://github.blog/open-source/introducing-stack-graphs/) (15 min), for why name resolution is hard. Read it for concepts only; the library is archived.
- Chip Huyen's free [Building A Generative AI Platform](https://huyenchip.com/2024/07/25/genai-platform.html) (35 min), a stand-in for her paid *AI Engineering*. The book's relevant chapters are listed in the [official ToC](https://github.com/chiphuyen/aie-book): Ch. 2 Sampling and Structured Outputs, Ch. 3 AI as a Judge, Ch. 5 Defensive Prompt Engineering, and Ch. 10 Architecture.
- The [Kang et al.](https://arxiv.org/abs/2406.14836) and [DocAgent](https://arxiv.org/abs/2504.08725) abstracts (5 min).
- Entries LLM01, LLM07 and LLM10 of the [OWASP 2026 list](https://genai.owasp.org/top-10-for-llm-applications-2026/) (10 min).

For the code-analysis side, Microsoft's [semantic analysis tutorial](https://learn.microsoft.com/en-us/dotnet/csharp/roslyn-sdk/get-started/semantic-analysis) shows precisely what syntax alone cannot tell you.

Skip or treat as stale:

- Jay Alammar's [Illustrated Transformer](https://jalammar.github.io/illustrated-transformer/). It covers the original encoder–decoder model and is redundant after 3Blue1Brown.
- The 2025 OWASP list. The 2026 edition renumbered it: Improper Output Handling moved from LLM05 to LLM10, and Excessive Agency from LLM06 to LLM03 ([OWASP 2025](https://genai.owasp.org/llm-top-10/)).
- Any Gemini tutorial built on `generateContent` with `response_schema`.
- Karpathy's user-level [How I use LLMs](https://www.youtube.com/watch?v=EWvNQjAaOHw).
- All RAG, fine-tuning and agent-framework material.

Old `ai.google.dev/gemini-api/docs/*` links now redirect to `aistudio.google.com/docs/*`.

For writing the detector knowledge pack, cite primary guidance rather than blog posts:

- **Bug 1:** [ASP.NET Core best practices on hot paths](https://learn.microsoft.com/en-us/aspnet/core/fundamentals/best-practices#keep-common-code-paths-fast), the [UAParser README](https://github.com/ua-parser/uap-csharp), and [issue #73](https://github.com/ua-parser/uap-csharp/issues/73).
- **Bug 2:** the [DI guidelines on captive dependencies](https://learn.microsoft.com/en-us/dotnet/core/extensions/dependency-injection-guidelines#captive-dependency).
- **Bug 3:** the [HttpClient guidelines](https://learn.microsoft.com/en-us/dotnet/fundamentals/networking/http/httpclient-guidelines#recommended-use).
- **Bug 4:** Fowler's [AsyncGuidance](https://github.com/davidfowl/AspNetCoreDiagnosticScenarios/blob/master/AsyncGuidance.md#avoid-using-taskresult-and-taskwait).

## Conclusion

AI prose about repositories is now a commodity that the largest vendors give away free. What none of them offers is calibrated doubt: every failure in the record is a confident statement with nothing marking it as a guess. This project's product is the label more than the explanation. The strongest demo moments show the tool marking uncertainty: a heuristic DI edge, a dashed LLM-inferred edge inside UAParser, a finding that says "on 3.1.47". A second advantage follows from the same design. Competitors publish rubric scores at best, and this project can publish its own precision and recall on the planted fixture, because the graph is deterministic and the golden tests are code assertions. A modest measured number beats an unmeasured claim in front of judges.

One cheap experiment would settle the biggest open question in this research and strengthen the pitch. Push the fixture repo publicly and run DeepWiki and Code Wiki on it before recording. Whether they notice the scoped `Parser` construction, and whether their diagrams show the DI edge, is unknown from any published source. A side-by-side on the planted bug would be the most persuasive 20 seconds of the video, whichever way it comes out.
