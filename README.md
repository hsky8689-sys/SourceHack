# Divebell

*Never dive into a codebase alone.*

**Paste a public GitHub repository. Get its function call graph, built by code, and documentation for any function at five depths of explanation, written by Gemini from evidence the code collected.**

> Live app: [divebell.vercel.app](https://divebell.vercel.app) · Demo video: _add the link_ · Built for [SourceHacks 2026](https://sourcehacksv1.devpost.com)

---

## The problem

The first question in an unfamiliar codebase is "what calls what?". Reading it by hand means jumping between files, losing the thread at every interface, and never knowing where your own code ends and a library's begins.

Divebell answers that question for a whole repository: it builds the **function call dependency graph** of a GitHub repo, then lets you open any function, see the tree of everything it calls, and read its documentation.

The graph comes from parsing, never from an LLM. Every edge in it says how sure we are:

| Label | Meaning |
|---|---|
| `resolved` | Declared types fix the target: a static call, a field of a known class, an import from a parsed file. |
| `heuristic` | The target rests on a stated assumption: DI picked the implementation of an interface, or one of 2–3 candidates matched. |
| `unresolved` | The analysis can't follow the call. It is shown as a dead end, with the reason, instead of a guess. A call with more than 3 candidate targets is always `unresolved`. |

## How it differs from other tools

AI documentation tools usually stop at a boilerplate description per function: what it does, its parameters, maybe an example. We write that too, but every doc also covers what the function sits inside of:

1. **The calls that lead into its subgraph.** The doc sees the path from an entry point (a controller, a route, `Main`) down to the function, the DI registrations that decide which implementation runs, and the function's callees up to three calls deep, including the source of the libraries it uses.
2. **Possible undefined or risky behavior in its successors.** Because the callees' real code is in the evidence, the doc can point out cost per call, thread-safety and hidden coupling in the code the function calls, not only in its own body. In our first live run, a level-5 doc of `DeviceDetails.CollectAttemptData` pointed out a race in the lazy creation of a `DatabaseReader` in the code it calls.
3. **Calls it can't see are reported as unknown, not guessed.** Each one goes into the evidence marked `UNKNOWN`, with the reason, and the model is told to say "unknown".
4. **Every sentence cites its evidence.** The model may only cite the evidence ids we gave it (the JSON schema enforces this), and code checks that each claim's code names appear in what it cites. A claim that fails is marked `unverified` and hidden, and the rest of the doc stays.

We deliberately don't use RAG, embeddings, vector databases, fine-tuning, agent frameworks or a chatbot. The model gets a small, numbered evidence pack and writes one structured answer.

## Who it's for

The core user is a **programmer** reading code they didn't write: onboarding to a new repository, reviewing a dependency, or tracing a bug across a library boundary.

The same function can be explained to very different readers. Every doc has **five levels**, and each level widens the evidence the model sees, not just the tone:

| Level | Written for | Evidence it sees | Max claims |
|---|---|---|---|
| 1 · Like I'm five | someone who has never programmed: no code words, one everyday analogy | the function | 4 |
| 2 · Beginner | someone learning to program: every step and term explained | the function | 6 |
| 3 · Developer | a developer new to this codebase: inputs, outputs, errors | + direct callees, + calls we couldn't follow | 8 |
| 4 · Senior | a senior engineer: DI lifetimes, performance, thread safety | + callees 2 deep, DI registrations, the path from the entry point | 10 |
| 5 · 35 years in | an expert: allocation, concurrency, internals across the library boundary | + callees 3 deep, **including library source** | 12 |

Each doc also includes a worked example: one run of the function on concrete inputs, step by step, with the line number each step runs.

The levels are not all equally hard to write, so they don't all go to the same model. A small prompt goes to a fast, light Gemini model, and only a large one spends a request on a strong model. See [step 3](#3-llm-handling-delegation-and-caching).

---

## How it works

Three steps. Steps 1 and 2 make **no LLM calls at all**: the cost of analyzing a repository is CPU and a few GitHub requests, known in advance. Gemini is called only in step 3, once per doc, when a user clicks for one.

```mermaid
flowchart LR
    GH[(GitHub repo)] --> P1
    subgraph P1 [1 · Parse: deterministic]
        Z[zipball at one commit] --> L[language per file] --> T[tree-sitter: symbols and calls] --> G[call graph + file tree]
    end
    P1 --> P2
    subgraph P2 [2 · Subgraph: user picks the root]
        R[root function] --> W[walk 1–8 levels deep] --> U[dead ends with reasons]
    end
    P2 --> P3
    subgraph P3 [3 · LLM: on click]
        E[evidence pack] --> S[predict token cost] --> M[pick a model tier] --> C[check citations]
    end
    P3 --> D[doc, cached by its evidence]
```

### 1. Data parsing from the repository

**Goal: turn a repository into a call graph without spending a single LLM token.**

1. **Pin the commit.** The branch name is turned into a commit SHA through GitHub's git refs API. The SHA is the cache key, so a repeated request skips the download.
2. **Download the zipball** of that commit and read it in memory.
3. **Classify every file's language deterministically.** [`tree-sitter-language-pack`](https://pypi.org/project/tree-sitter-language-pack/) names the language from the path or the shebang. Our rules then drop noise: checked-in dependencies, editor folders, each toolchain's build output (`bin/` is build output for C# but often scripts in a Python repo), generated files, and anything over 1 MB. A file's language comes from code, never from the LLM. ([`analysis/languages.py`](backend/analysis/languages.py))
4. **Parse with tree-sitter**, through one of two adapters:
   - **Deep tier: C#.** Type-aware resolution through fields, interfaces and dependency-injection registrations. For NuGet packages the unresolved calls point into, it follows the package's repository URL, downloads the library source at the version the project pins, and resolves the project again with the library included. ([`analysis/csharp/`](backend/analysis/csharp))
   - **Generic tier: Python, JavaScript, TypeScript, Java, Go, PHP.** The language pack's tags queries, plus parameter types, class bases and imports read from the syntax. A language joins only once it passes the same six-language test program ([the program](backend/analysis/tests/fixtures/rosetta), [its test](backend/analysis/tests/test_generic.py)). ([`analysis/generic.py`](backend/analysis/generic.py))
5. **Build the graphs.**
   - the **call graph** ([networkx](https://networkx.org/)), where every edge carries its `resolved` / `heuristic` / `unresolved` label and its call sites ([`analysis/graph.py`](backend/analysis/graph.py));
   - the **file structure**: every project file with the functions it declares, in line order, each marked with the kind of entry point it is, if any. This is the tree the user browses ([`analysis/tree.py`](backend/analysis/tree.py)).

Other languages are detected and counted, so the summary shows what the repository contains, but they aren't parsed.

### 2. Custom node subgraph computing

**The root of all roots.** A call graph needs somewhere to start. In a textbook program that's `main`. In real projects it almost never is: frameworks call controllers, route handlers, middleware and background services by reflection, so nothing in the code calls them. A graph rooted at `Program.cs` showed only a small part of our C# demo repository, because most of it hangs under controllers.

Finding the true roots of every project on this earth would mean modeling every framework's routing, reflection and DI conventions, or paying an LLM to read the whole repository and guess. That is very hard to get right and possibly expensive, and it would still be a guess.

So we split the problem:

- **Known entry points are found by convention:** controllers, `app.Map*` lambdas, middleware, hosted services and `Main` in C#; `main` functions, Spring `@*Mapping` methods, Flask and FastAPI routes, and top-level module code elsewhere. They are marked in the file tree and give a sensible default.
- **The user picks the root.** Open any file in the tree, pick any function, and it becomes the root of the subgraph. That is cheap for us and is usually what a programmer wants anyway: "show me what *this* does".

From the chosen root, the walk ([`analysis/tree.py`](backend/analysis/tree.py), [`analysis/explore.py`](backend/analysis/explore.py)):

- follows calls in source order, 1 to 8 levels deep (default 4), up to 400 nodes;
- expands each function once: later appearances are marked `seen`, calls back up the branch `recursive`;
- shows library functions as leaves (their code appears in level-5 docs);
- marks the branches cut by the depth or size limit as `more`, so any of them can become the next root;
- shows a dead end only where it actually stops the walk (a call the resolver couldn't place, or a package that wasn't expanded), with the reason. Plain standard-library calls are counted, not drawn.

### 3. LLM handling: delegation and caching

**Gemini is called once per doc, on click, never up front.** Generating docs for a whole repository in advance would spend the free tier's daily requests on functions nobody opens.

**The evidence pack.** For the chosen function and level, code collects numbered evidence (`E1`, `E2`, ...): the function's lines, its callees' lines, `UNKNOWN` entries, DI registrations and the path from the entry point, capped at 24,000 characters. Repository text is fenced as data, so a comment that tries to give the model instructions is treated as text. ([`analysis/docs.py`](backend/analysis/docs.py))

**Delegation by predicted cost.** On the free tier, requests run out before money does, and the strongest models have the fewest requests a day. So before calling anything, we predict the prompt's size (characters ÷ 4 ≈ tokens) and pick a tier ([`analysis/routing.py`](backend/analysis/routing.py), [`api/routing.py`](backend/api/routing.py)):

| Tier | When | Model chain (first with room wins) | Thinking |
|---|---|---|---|
| SMALL | under ~1,500 tokens | `gemini-3.5-flash-lite` → `gemini-3.1-flash-lite` → `gemini-3.6-flash` | minimal |
| MEDIUM | in between | `gemini-3.6-flash` → `gemini-3.8-flash` → `gemini-3.5-flash-lite` | low |
| LARGE | over ~8,000 tokens, or level 5 on anything bigger than SMALL | `gemini-4-hydrogen` → `gemini-3.8-flash` → `gemini-3.6-flash` | medium |

Measured on the 358 functions of our C# demo repository: level 1 is 98 % SMALL, level 3 is 85 % SMALL, and level 5 is 72 % SMALL and 28 % LARGE. Most explanations never touch the scarce models.

- We count each model's requests and tokens ourselves, because Google doesn't report what's left. A `429` is the ground truth: it blocks that model (for a minute, or until the daily reset) and the request moves on to the next model in the chain ([`api/quota.py`](backend/api/quota.py)).
- The SDK's own retries are off, so a spent model fails fast instead of waiting up to a minute.
- One doc costs exactly one request: a claim that fails verification is hidden, never sent back for a second try.
- Budgets are per repository and per day (`DOCS_PER_REPO_PER_DAY`, `DOCS_PER_DAY`), not per IP: there are no logins, and a VPN defeats client-based limits. If every model is spent, the repository's budget is refunded ([`api/budget.py`](backend/api/budget.py)).

**Caching, in memory and in Vercel's cache.** Everything expensive is cached cache-aside over two layers ([`api/cache.py`](backend/api/cache.py)):

1. an **in-process LRU** per server instance, so a warm instance answers a repeat request without any network call;
2. **Vercel's runtime cache**, regional, shared by every instance and kept across deploys, so a cold instance still finds the work another one did.

| What | Key |
|---|---|
| a repository's analysis | `owner/repo@commit` and the package limit |
| an expanded library | `package@version` |
| a doc | a hash of its evidence pack, level and prompt version |
| a source file | the file at the analyzed commit |

The doc key is the interesting one. It hashes the evidence, not the commit and not the model. After a new commit, a doc is rewritten only if the code it was written from changed, and a doc is reused whichever model wrote it. Every key also includes a hash of our own analysis code, so a deploy that changes the analysis never reads stale results. Cache errors count as misses: the cache can make a request faster, never make it fail.

---

## Tech stack

- **Backend:** Django on Python 3.12, managed with [uv](https://docs.astral.sh/uv/); tree-sitter, networkx, Pydantic; Gemini through the `google-genai` SDK (Interactions API, structured JSON output).
- **Frontend:** React 19, TypeScript, Vite, Tailwind.
- **Hosting:** Vercel: the Python runtime for the API, the runtime cache for shared caching.

## Run it locally

Backend, from `backend/`:

```powershell
uv sync
uv run python manage.py runserver
```

Create `backend/.env` (never commit it):

| Variable | Default | What it does |
|---|---|---|
| `GEMINI_API_KEY` | | Required for live docs. A free-tier key from Google AI Studio. |
| `GITHUB_TOKEN` | | Optional. Raises GitHub's API limit from 60 to 5,000 requests an hour. |
| `LLM_FAKE` | off | `1` answers without calling Gemini, for demos and tests. |
| `MAX_PACKAGES` | 5 | Libraries one analysis may download and parse. `0` turns expansion off. |
| `DOCS_PER_REPO_PER_DAY` | 25 | New docs a day for one repository. Cached docs are free. |
| `DOCS_PER_DAY` | 100 | New docs a day in total. |
| `GEMINI_FORCE_MODEL` | | Pins one model instead of routing, for trying a model out. |

Frontend, from `frontend/interface/` (it proxies `/api` to `http://127.0.0.1:8000`):

```powershell
npm install
npm run dev
```

## API

All under `/api/`. Every endpoint except `quota` takes `repo_url` and a `branch` or `commit`.

| Endpoint | Method | Returns | Calls Gemini? |
|---|---|---|---|
| `analysis` | POST | the analysis summary: files, languages, packages, edge counts | no |
| `files` | POST | the file tree with each file's functions | no |
| `tree` | POST | call trees from Program.cs or `main`, or from the `root` you name, `depth` 1–8 | no |
| `unknowns` | POST | the calls the analysis couldn't follow, with reasons | no |
| `source` | POST | a parsed file's source at the analyzed commit | no |
| `docs` | POST | one function's doc at `level` 1–5 | only when the doc isn't cached yet |
| `quota` | GET | each model's limits, today's count, and whether it's blocked | no |

## Known limits

- The deep, type-aware tier is C# only. The other six languages use the generic tier, where a match by name alone is labelled `heuristic`.
- .NET's own types (`HttpClient`, `Regex`) are not parsed, so calls into them show as standard-library calls, not as code.
- On Gemini's free tier, Google may use the submitted content to improve its products. Analyze public code only.

## Built at SourceHacks 2026