"""Daily budgets for new Gemini docs, per repository and in total (decided 2026-12-12).

There is no login, and IP or User-Agent limits fall to a VPN, so the budget is spent per project:
the thing that costs quota. The total cap is what protects the free quota; an attacker can switch
repositories as easily as IPs. The per-repo cap keeps one repository from using up the day.

Counters live in Vercel's runtime cache (shared by instances), and in memory where it isn't available.
Its get-then-set isn't atomic: a burst of simultaneous requests can overshoot a cap by a few.
Days are UTC.
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

from api.cache import DAY, Remote


class Budget:
    def __init__(self, remote: Remote | None):
        self.remote = remote
        self._memory: dict[str, int] = {}
        self._lock = threading.Lock()

    def spend(self, repo: str, per_repo: int, total: int) -> tuple[bool, dict]:
        """Take one doc from today's budgets if both have room; (allowed, what is left and when it resets)."""
        now = datetime.now(timezone.utc)
        repo_key, total_key = self._keys(repo, now)
        resets = (now + timedelta(days=1)).strftime("%Y-%m-%dT00:00:00Z")
        with self._lock:
            used_repo, used_total = self._get(repo_key), self._get(total_key)
            if used_repo >= per_repo:
                return False, {"limit": "repository", "per_repo": per_repo, "resets": resets}
            if used_total >= total:
                return False, {"limit": "total", "per_day": total, "resets": resets}
            self._set(repo_key, used_repo + 1)
            self._set(total_key, used_total + 1)
        return True, {"repo_left": per_repo - used_repo - 1, "total_left": total - used_total - 1, "resets": resets}

    def refund(self, repo: str) -> None:
        """Give back a doc that spend() took, when no model could write it."""
        with self._lock:
            for key in self._keys(repo, datetime.now(timezone.utc)):
                self._set(key, max(self._get(key) - 1, 0))

    @staticmethod
    def _keys(repo: str, now: datetime) -> tuple[str, str]:
        day = now.strftime("%Y-%m-%d")
        return f"budget:{day}:repo:{repo.lower()}", f"budget:{day}:all"

    def clear(self) -> None:
        with self._lock:
            self._memory.clear()

    def _get(self, key: str) -> int:
        stored = None
        if self.remote is not None:
            try:
                stored = self.remote.get(key)
            except Exception:
                stored = None
        counted = int(stored) if stored is not None and stored.isdigit() else 0
        return max(counted, self._memory.get(key, 0))  # memory covers a Vercel cache that is off or forgot

    def _set(self, key: str, value: int) -> None:
        self._memory[key] = value
        if self.remote is not None:
            try:
                self.remote.set(key, str(value), 2 * DAY, "budget")
            except Exception:
                pass
