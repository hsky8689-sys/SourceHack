"""Which model tier a doc needs, from the size of what is sent (docs/llm-routing.md).

On the free tier every doc costs one request whatever its size, and the strong models have the fewest
requests a day. So a small prompt goes to a small model, and only a big one, or a level-5 doc of
anything bigger than small, is worth one of the large tier's requests. The thresholds are first
guesses: check them against real packs before trusting them.
"""
from __future__ import annotations

from enum import Enum

SMALL_MAX_TOKENS = 1_500   # under this: SMALL
LARGE_MIN_TOKENS = 8_000   # over this: LARGE
CHARS_PER_TOKEN = 4        # a rough average for English and code


class Tier(str, Enum):
    SMALL = "small"
    MEDIUM = "medium"
    LARGE = "large"


def estimate_tokens(*texts: str) -> int:
    """Input tokens for these texts, roughly: about 4 characters a token."""
    return sum(len(t) for t in texts) // CHARS_PER_TOKEN + 1


def tier_for(tokens: int, level_number: int) -> Tier:
    if tokens < SMALL_MAX_TOKENS:
        return Tier.SMALL  # a level-5 doc of a function with nothing under it is still small
    if tokens > LARGE_MIN_TOKENS or level_number == 5:
        return Tier.LARGE
    return Tier.MEDIUM
