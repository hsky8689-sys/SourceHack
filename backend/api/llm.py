"""The only module that talks to Gemini (free tier: never enable billing; Google may use what is sent).

LLM_FAKE=1 answers without calling Gemini (tests, offline work, saving the daily quota): a description,
a risk and a one-step example, all citing the first evidence and clearly marked as fake.
"""
from __future__ import annotations

import json
import logging
import os
import re

from django.conf import settings

log = logging.getLogger(__name__)


class LLMUnavailable(Exception):
    """Gemini didn't answer usefully: no key, quota spent, network, or a reply that isn't the JSON asked for."""


class RateLimited(LLMUnavailable):
    """HTTP 429 from one model: its per-minute or per-day limit ran out. The next model may still answer."""

    def __init__(self, model: str, per_day: bool, retry_after: float | None, detail: str):
        super().__init__(f"{model} rate limited ({'per day' if per_day else 'per minute'}): {detail[:200]}")
        self.model, self.per_day, self.retry_after = model, per_day, retry_after


_client = None
_logged_429 = False


def generate_json(system: str, user: str, schema: dict, *, model: str, thinking_level: str | None,
                  temperature: float = 0.2, timeout: float = 90) -> str:
    """`model`'s reply as JSON text that follows `schema`. Raises RateLimited on a 429, LLMUnavailable otherwise."""
    if settings.LLM_FAKE:
        return _fake(user, schema)
    global _client
    try:
        if _client is None:
            from google import genai  # imported here so tests and fake mode don't need it loaded
            from google.genai import types
            # attempts=1: no retries. By default the SDK retries a 429 four times with waits of up to 60 s,
            # which would hold the request on a spent model instead of moving on to the next one.
            _client = genai.Client(http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1)))
        config = {"temperature": temperature}
        if thinking_level:
            config["thinking_level"] = thinking_level
        interaction = _client.interactions.create(
            model=model,
            system_instruction=system,
            input=user,
            response_format={"type": "text", "mime_type": "application/json", "schema": schema},
            generation_config=config,
            store=False,  # don't keep the conversation on Google's side
            timeout=timeout,
        )
        log.info("Gemini %s (thinking %s) usage: %s", model, thinking_level, getattr(interaction, "usage", None))
        return interaction.output_text
    except Exception as e:  # the SDK raises many types; the caller only needs to know it failed, and how
        limited = rate_limited(model, e)
        if limited is not None:
            raise limited from e
        raise LLMUnavailable(f"{type(e).__name__}: {str(e)[:200]}") from e


def rate_limited(model: str, error: Exception) -> RateLimited | None:
    """RateLimited if `error` is a 429, with which limit ran out and how long to wait, read from the body's text
    so that a format change can't crash. The Interactions API's body, seen 2026-12-12:
    {"error": {"message": "Rate limit exceeded for model gemini-3.8-flash (limit: 20 requests per day on
    Free Tier). Please retry in 20h53m31s or upgrade your tier at https://ai.dev/rate-limit.",
    "code": "too_many_requests"}}. Older APIs said "PerDay" in a quota id and gave a retryDelay like "17s"."""
    global _logged_429
    status = getattr(error, "status_code", None) or getattr(error, "code", None)
    if status != 429 and "RESOURCE_EXHAUSTED" not in str(error):
        return None
    body = getattr(error, "body", None) or getattr(error, "details", None)
    text = json.dumps(body, default=str) if body is not None else str(error)
    if not _logged_429:  # once per instance: shows what Google's 429 body looks like
        log.warning("First 429 from %s, body: %s", model, text[:2000])
        _logged_429 = True
    per_day = bool(re.search(r"per ?day", text, re.I))
    return RateLimited(model, per_day, _retry_after(text), text)


def _retry_after(text: str) -> float | None:
    """Seconds to wait: "retry in 20h53m31s" (Interactions API) or "retryDelay": "17s"."""
    wait = re.search(r"retry in ((?:\d+(?:\.\d+)?[hms])+)", text, re.I)
    if wait:
        units = {"h": 3600, "m": 60, "s": 1}
        return sum(float(n) * units[u] for n, u in re.findall(r"(\d+(?:\.\d+)?)([hms])", wait.group(1)))
    delay = re.search(r"retryDelay\W+(\d+(?:\.\d+)?)s", text)
    return float(delay.group(1)) if delay else None


def _fake(user: str, schema: dict) -> str:
    first = schema["$defs"]["Claim"]["properties"]["evidence_ids"]["items"]["enum"][0]
    numbered = re.search(r"^(\d+)\|", user, re.M)  # the first numbered line of the first evidence
    line = int(numbered.group(1)) if numbered else 0
    return json.dumps({
        "claims": [{"section": "description", "evidence_ids": [first], "symbols": [],
                    "text": "(fake LLM) This is where Gemini's description goes."},
                   {"section": "risk", "evidence_ids": [first], "symbols": [],
                    "text": "(fake LLM) This is where a risk goes."}],
        "example": {"scenario": "(fake LLM) Example inputs.", "result": "(fake LLM) What the run returns.",
                    "steps": [{"line": line, "evidence_ids": [first], "text": "(fake LLM) The first step."}]},
    })


def configured() -> bool:
    return settings.LLM_FAKE or bool(os.environ.get("GEMINI_API_KEY"))
