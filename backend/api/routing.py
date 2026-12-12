"""The free models, their limits, and which ones each tier tries in order (docs/llm-routing.md).

A tier's chain is walked in order: the first model whose counts have room writes the doc, and a 429
moves on to the next. Limits are per model and per Google project, and reset at midnight Pacific.

The limits come from https://aistudio.google.com/rate-limit (Google publishes them nowhere else).
None means "not filled in": the model is still counted, but only a 429 stops it.
GEMINI_FORCE_MODEL (in .env) replaces every chain with that one model, for trying a model out.
"""
from __future__ import annotations

from dataclasses import dataclass

from django.conf import settings

from analysis.routing import Tier


@dataclass(frozen=True)
class ModelSpec:
    id: str
    rpm: int | None = None   # requests per minute
    tpm: int | None = None   # input tokens per minute
    rpd: int | None = None   # requests per day


MODELS = {m.id: m for m in (
    ModelSpec("gemini-4-hydrogen"),
    ModelSpec("gemini-3.8-flash", rpd=20),  # from Google's own 429 message, 2026-12-12
    ModelSpec("gemini-3.6-flash"),
    ModelSpec("gemini-3.5-flash-lite"),
    ModelSpec("gemini-3.1-flash-lite"),
)}

CHAINS = {
    Tier.SMALL: ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.6-flash"),
    Tier.MEDIUM: ("gemini-3.6-flash", "gemini-3.8-flash", "gemini-3.5-flash-lite"),
    Tier.LARGE: ("gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.6-flash"),
}

# Always sent: Hydrogen would otherwise think at "high" on every doc, which is slow.
THINKING = {Tier.SMALL: "minimal", Tier.MEDIUM: "low", Tier.LARGE: "medium"}
NO_MINIMAL = {"gemini-3.8-flash", "gemini-4-hydrogen"}  # "minimal" is an error on these (thinking docs)

# Seconds to wait for one answer. Measured 2026-12-12 on a one-sentence question: Flash-Lite under 1 s,
# 3.6 Flash 22 s, Hydrogen 50 s. A doc's prompt is far bigger. A timed-out call fails the doc (it has
# probably used quota), so the large tier gets most of Vercel's 300 s; 429s before it come back in seconds.
TIMEOUT = {Tier.SMALL: 60, Tier.MEDIUM: 150, Tier.LARGE: 240}


def chain(tier: Tier) -> list[ModelSpec]:
    forced = settings.GEMINI_FORCE_MODEL
    if forced:
        return [MODELS.get(forced, ModelSpec(forced))]
    return [MODELS[m] for m in CHAINS[tier]]


def thinking(tier: Tier, model: str) -> str:
    level = THINKING[tier]
    if level == "minimal" and (model in NO_MINIMAL or model.startswith("gemini-4")):
        return "low"
    return level
