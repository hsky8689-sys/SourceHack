"""Puts a doc together: evidence from the cached analysis, then the docs cache, then the budget, then Gemini.

Source code is read file by file from raw.githubusercontent.com at the analyzed commit (the project)
or at the commit framework expansion used (a library), and cached; the analysis itself keeps no source.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime

from django.conf import settings
from pydantic import ValidationError

from analysis.csharp.unknowns import stop_rule
from analysis.docs import LEVELS, ReadFile, build_pack, check, draft_schema, pack_hash, prompt
from analysis.graph import build_graph
from analysis.routing import Tier, estimate_tokens, tier_for
from api.budget import Budget
from api.cache import DOCS, SOURCES, VERCEL
from api.llm import LLMUnavailable, RateLimited, generate_json
from api.quota import PACIFIC, QuotaTracker, next_pacific_midnight
from api.routing import TIMEOUT, chain, thinking
from api.sources import file_text
from sourcehack2026.models import Analysis, DocDraft, FunctionDoc, SourceFile, Symbol

log = logging.getLogger(__name__)

BUDGET = Budget(VERCEL)
QUOTA = QuotaTracker(VERCEL)


class OverBudget(Exception):
    def __init__(self, info: dict):
        super().__init__(info)
        self.info = info


class AllModelsBusy(Exception):
    """No model in the tier's chain had room, or every one answered 429. Nothing was spent."""

    def __init__(self, info: dict):
        super().__init__(info)
        self.info = info


class GenerationNotRequested(Exception):
    """The doc isn't cached and the request didn't ask for a new one (debug mode). Nothing was spent."""


def document(analysis: Analysis, function_id: str, level_number: int,
             fresh: bool = False, may_generate: bool = True) -> tuple[FunctionDoc, str, dict | None]:
    """(the doc, where it came from: memory, vercel or computed, what is left of today's budget if computed).

    fresh: write a new doc even if one is cached ("Generate new explanation"), and replace the cached one.
    may_generate: False serves cached docs only and raises GenerationNotRequested instead of calling the LLM.
    """
    symbols = {s.id: s for s in analysis.extraction.symbols}
    subject, level = symbols[function_id], LEVELS[level_number]
    graph = build_graph(analysis.extraction.symbols, analysis.extraction.call_sites, analysis.resolution.edges)
    rule = stop_rule(analysis.extraction.usings, analysis.packages, analysis.extraction.symbols)
    pack = build_pack(graph, symbols, function_id, level, read_file_for(analysis), describe_unknown_for(analysis, rule),
                      analysis.resolution.registrations, analysis.resolution.entry_points)
    key = pack_hash(level, pack, fake=settings.LLM_FAKE)
    if not fresh:
        cached, source = DOCS.lookup(key)
        if cached is not None:
            return cached, source, None
    if not may_generate:  # before the budget: a refused request costs the repository nothing
        raise GenerationNotRequested()
    allowed, budget = BUDGET.spend(analysis.repo, settings.DOCS_PER_REPO_PER_DAY, settings.DOCS_PER_DAY)
    if not allowed:
        raise OverBudget(budget)
    system, user = prompt(subject, level, pack)
    tokens = estimate_tokens(system, user)
    try:
        # a regenerated doc is asked for with more variety: the same temperature gives nearly the same words
        reply, model = ask(system, user, draft_schema(pack), tier_for(tokens, level.number), tokens,
                           temperature=0.8 if fresh else 0.2)
    except AllModelsBusy:
        BUDGET.refund(analysis.repo)  # no model answered, so this doc cost the repository nothing
        raise
    try:
        draft = DocDraft.model_validate_json(reply)
    except ValidationError as e:
        raise LLMUnavailable(f"the reply didn't follow the schema: {str(e)[:200]}") from e
    doc = check(subject, level, pack, draft, model)
    if doc.claims:  # a doc with nothing verified isn't kept: the next request tries again
        DOCS.set(key, doc)
    return doc, "computed", budget


def ask(system: str, user: str, schema: dict, tier: Tier, tokens: int, temperature: float) -> tuple[str, str]:
    """(the reply, the model that wrote it): the first model in the tier's chain with room that doesn't answer 429.

    Only a 429 moves on. A timeout or any other error fails the doc: that request has probably used quota.
    """
    if settings.LLM_FAKE:
        return generate_json(system, user, schema, model="fake", thinking_level=None, temperature=temperature), "fake"
    for spec in chain(tier):
        if not QUOTA.has_room(spec, tokens):
            continue
        QUOTA.count(spec, tokens)
        try:
            reply = generate_json(system, user, schema, model=spec.id, thinking_level=thinking(tier, spec.id),
                                  temperature=temperature, timeout=TIMEOUT[tier])
            return reply, spec.id
        except RateLimited as e:
            now = time.time()
            # Google's own wait when it gives one, else the daily reset or a minute
            until = now + e.retry_after if e.retry_after else next_pacific_midnight(now) if e.per_day else now + 60
            QUOTA.block(spec.id, until, now)
            log.warning("%s; blocked until %s, trying the next model", e, datetime.fromtimestamp(until, PACIFIC))
    blocked = [t for t in (QUOTA.blocked_until(spec.id) for spec in chain(tier)) if t]
    soonest = min(blocked) if blocked else next_pacific_midnight(time.time())  # counted out: the next day
    raise AllModelsBusy({"tier": tier.value, "retry_at": datetime.fromtimestamp(soonest, PACIFIC).isoformat()})


def read_file_for(analysis: Analysis) -> ReadFile:
    """symbol -> the text of its file, at the commit it was analyzed at; cached per file."""
    libraries = {f"{p.package}@{p.version}": p for p in analysis.packages if p.repository and p.commit}

    def read(symbol: Symbol) -> str | None:
        if symbol.origin == "library":
            package = libraries.get(symbol.package or "")
            if package is None:
                return None
            repository, ref = package.repository, package.commit
        else:
            repository, ref = analysis.repo, analysis.commit
        key = f"{repository}@{ref}:{symbol.location.file}"
        cached = SOURCES.get(key)
        if cached is not None:
            return cached.text
        owner, repo = repository.split("/", 1)
        text = file_text(owner, repo, ref, symbol.location.file)
        if text is not None:
            SOURCES.set(key, SourceFile(text=text))
        return text
    return read


def describe_unknown_for(analysis: Analysis, rule):
    """The UNKNOWN evidence for a dead end the walk would stop at; None for low-level calls."""
    reports = {p.package: p for p in analysis.packages}

    def describe(dead_end: str, node: dict, edge: dict) -> str | None:
        unknown = rule(dead_end, node, edge)
        if unknown is None:
            return None
        text = f"`{node.get('name')}`: {edge['calls'][0]['reason']}."
        if unknown.points_into:
            where = ", ".join(f"{name} {reports[name].version} ({reports[name].status}: {reports[name].reason})"
                              for name in unknown.points_into)
            text += f" It may be in {where}; that source was not analyzed."
        return text
    return describe
