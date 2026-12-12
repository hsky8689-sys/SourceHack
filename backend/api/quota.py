"""Our own count of each model's requests and input tokens, because Google doesn't say what is left.

Per model: requests and input tokens this minute, requests this Pacific day (Google's daily limits
reset at midnight Pacific), and a "blocked until" time set by a 429. A model has room while every
filled-in limit is under SAFETY of its value and it isn't blocked. A 429 is the ground truth; the
counts only avoid calls that would fail anyway.

Counters live in Vercel's runtime cache (shared by instances), and in memory where it isn't available.
Its get-then-set isn't atomic, so a burst of simultaneous requests can overshoot: hence the margin.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from api.cache import DAY, MINUTE, Remote
from api.routing import MODELS, ModelSpec

PACIFIC = ZoneInfo("America/Los_Angeles")
SAFETY = 0.9  # stop at 90 % of each limit


def pacific_day(now: float) -> str:
    return datetime.fromtimestamp(now, PACIFIC).strftime("%Y-%m-%d")


def next_pacific_midnight(now: float) -> float:
    today = datetime.fromtimestamp(now, PACIFIC).replace(hour=0, minute=0, second=0, microsecond=0)
    # adding a day to the date, not 86,400 seconds: a day can be 23 or 25 hours long
    tomorrow = (today.replace(tzinfo=None) + timedelta(days=1)).replace(tzinfo=PACIFIC)
    return tomorrow.timestamp()


class QuotaTracker:
    def __init__(self, remote: Remote | None):
        self.remote = remote
        self._memory: dict[str, float] = {}
        self._lock = threading.Lock()

    def has_room(self, spec: ModelSpec, tokens: int, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        if self.blocked_until(spec.id, now) > now:
            return False
        day, minute = self._keys(spec.id, now)
        checks = ((spec.rpd, self._get(f"{day}:requests"), 1), (spec.rpm, self._get(f"{minute}:requests"), 1),
                  (spec.tpm, self._get(f"{minute}:tokens"), tokens))
        return all(limit is None or used + adding <= limit * SAFETY for limit, used, adding in checks)

    def count(self, spec: ModelSpec, tokens: int, now: float | None = None) -> None:
        """One request about to be sent, with about `tokens` input tokens."""
        now = time.time() if now is None else now
        day, minute = self._keys(spec.id, now)
        with self._lock:
            current = int(now // MINUTE)  # forget minutes that are over, so memory doesn't grow all day
            for old in [k for k in self._memory if ":minute:" in k and int(k.rsplit(":", 2)[1]) < current - 1]:
                del self._memory[old]
            for key, add, ttl in ((f"{day}:requests", 1, 2 * DAY), (f"{minute}:requests", 1, 2 * MINUTE),
                                  (f"{minute}:tokens", tokens, 2 * MINUTE)):
                self._set(key, self._get(key) + add, ttl)

    def block(self, model: str, until: float, now: float | None = None) -> None:
        now = time.time() if now is None else now
        with self._lock:
            self._set(f"quota:{model}:blocked", until, max(int(until - now), 1))

    def blocked_until(self, model: str, now: float | None = None) -> float:
        until = self._get(f"quota:{model}:blocked")
        return until if until > (time.time() if now is None else now) else 0.0

    def status(self, now: float | None = None) -> list[dict]:
        """Every model's limits, today's count, and why it can't be used right now, if it can't."""
        now = time.time() if now is None else now
        rows = []
        for spec in MODELS.values():
            day, minute = self._keys(spec.id, now)
            until = self.blocked_until(spec.id, now)
            rows.append({"model": spec.id, "limits": {"rpm": spec.rpm, "tpm": spec.tpm, "rpd": spec.rpd},
                         "today": int(self._get(f"{day}:requests")),
                         "this_minute": {"requests": int(self._get(f"{minute}:requests")),
                                         "tokens": int(self._get(f"{minute}:tokens"))},
                         "blocked_until": datetime.fromtimestamp(until, PACIFIC).isoformat() if until else None,
                         "available": self.has_room(spec, 0, now)})
        return rows

    def clear(self) -> None:
        with self._lock:
            self._memory.clear()

    @staticmethod
    def _keys(model: str, now: float) -> tuple[str, str]:
        return f"quota:{model}:day:{pacific_day(now)}", f"quota:{model}:minute:{int(now // MINUTE)}"

    def _get(self, key: str) -> float:
        stored = None
        if self.remote is not None:
            try:
                stored = self.remote.get(key)
            except Exception:
                stored = None
        try:
            counted = float(stored) if stored is not None else 0.0
        except ValueError:
            counted = 0.0
        return max(counted, self._memory.get(key, 0.0))  # memory covers a Vercel cache that is off or forgot

    def _set(self, key: str, value: float, ttl: int) -> None:
        self._memory[key] = value
        if self.remote is not None:
            try:
                self.remote.set(key, repr(value), ttl, "quota")
            except Exception:
                pass
