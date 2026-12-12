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


_client = None


def generate_json(system: str, user: str, schema: dict, temperature: float = 0.2) -> str:
    """Gemini's reply as JSON text that follows `schema`."""
    if settings.LLM_FAKE:
        return _fake(user, schema)
    global _client
    try:
        if _client is None:
            from google import genai  # imported here so tests and fake mode don't need it loaded
            _client = genai.Client()  # reads GEMINI_API_KEY
        interaction = _client.interactions.create(
            model=settings.GEMINI_MODEL,
            system_instruction=system,
            input=user,
            response_format={"type": "text", "mime_type": "application/json", "schema": schema},
            generation_config={"temperature": temperature},
            store=False,  # don't keep the conversation on Google's side
            timeout=90,
        )
        log.info("Gemini %s usage: %s", settings.GEMINI_MODEL, getattr(interaction, "usage", None))
        return interaction.output_text
    except Exception as e:  # the SDK raises many types; the view only needs to know it failed
        raise LLMUnavailable(f"{type(e).__name__}: {str(e)[:200]}") from e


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
