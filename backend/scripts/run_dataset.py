"""Run the analysis on the generic tier's dataset of real repositories and save the numbers.

Usage, from backend/:  uv run python scripts/run_dataset.py [owner/repo ...]
Writes docs/generic-tier-results.json. Each repo is pinned to the commit its default branch had at the run,
so a rerun with --pinned analyzes exactly the same code. No LLM calls: steps 1-7 of the pipeline only.
"""
from __future__ import annotations

import json
import os
import random
import sys
import time
from collections import Counter
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "sourcehack2026.settings")

import django  # noqa: E402

django.setup()

import requests  # noqa: E402

from api.utils import github_headers, resolve_commit  # noqa: E402
from api.views import run_analysis, summary  # noqa: E402

DATASET = {
    "sindresorhus/ky": "TypeScript HTTP client: small and clean",
    "spring-projects/spring-petclinic": "Java: Spring DI, controllers called by reflection",
    "go-chi/chi": "Go: router, middleware chains",
    "slimphp/Slim": "PHP: framework with a middleware pipeline",
    "hsky8689-sys/SourceHack": "Python + TypeScript: this project, analyzing itself",
}
OUT = BACKEND.parent / "docs" / "generic-tier-results.json"


def default_branch(repo: str) -> str:
    response = requests.get(f"https://api.github.com/repos/{repo}", headers=github_headers(), timeout=30)
    response.raise_for_status()
    return response.json()["default_branch"]


def run(repo: str, commit: str | None, branch: str | None = None) -> dict:
    owner, name = repo.split("/")
    branch = branch or default_branch(repo)
    commit = commit or resolve_commit(owner, name, branch)
    started = time.perf_counter()
    analysis = run_analysis(owner, name, commit, max_packages=0)
    seconds = round(time.perf_counter() - started, 1)

    symbols = {s.id: s for s in analysis.extraction.symbols}
    sites = {c.id: c for c in analysis.extraction.call_sites}
    by_language: dict[str, Counter] = {}
    for s in symbols.values():
        by_language.setdefault(s.language, Counter())["functions" if s.kind != "class" and s.kind != "interface" else "types"] += 1
    for e in analysis.resolution.edges:
        language = symbols[e.caller_id].language
        by_language.setdefault(language, Counter())[e.resolution] += 1
    unresolved = Counter(sites[e.call_site_id].name for e in analysis.resolution.edges if e.callee_id is None)
    heuristic = [e for e in analysis.resolution.edges if e.resolution == "heuristic"]
    sample = random.Random(7).sample(heuristic, min(10, len(heuristic)))
    return {
        "repo": repo, "commit": commit, "branch": branch, "why": DATASET.get(repo, ""), "seconds": seconds,
        "summary": summary(analysis),
        "by_language": {k: dict(v) for k, v in sorted(by_language.items())},
        "top_unresolved": unresolved.most_common(15),
        "heuristic_sample": [{"call": sites[e.call_site_id].callee_text, "at": e.call_site_id,
                              "target": e.callee_id, "reason": e.reason} for e in sample],
    }


def main() -> None:
    pinned = "--pinned" in sys.argv
    repos = [a for a in sys.argv[1:] if not a.startswith("--")] or list(DATASET)
    previous = {r["repo"]: r for r in json.loads(OUT.read_text())} if OUT.exists() else {}
    for repo in repos:
        commit = previous.get(repo, {}).get("commit") if pinned else None
        print(f"{repo} ...", flush=True)
        result = run(repo, commit, previous.get(repo, {}).get("branch"))
        previous[repo] = result
        counts = result["summary"]["counts"]
        print(f"  {result['seconds']} s, {counts['symbols']} symbols, {counts['call_sites']} calls, "
              f"edges {counts['edges']}, files with errors: {len(result['summary']['files_with_errors'])}")
    OUT.write_text(json.dumps(list(previous.values()), indent=2) + "\n")
    print(f"saved {OUT}")


if __name__ == "__main__":
    main()
