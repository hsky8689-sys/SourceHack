"""Caching for the analysis API: an in-process LRU in front of Vercel's runtime cache, read cache-aside.

Two layers:
- memory: an LRU per server instance. On Vercel a warm instance serves many requests, so a repeat
  request skips even the network; a cold start begins empty.
- vercel: Vercel's runtime cache, one per region, shared by every instance and kept across deploys.
  Vercel evicts it least-recently-used too, once the team's fixed storage is full. Items are at most
  2 MB. The Hobby plan never bills for it: past 1M reads or 200K writes a month it pauses until the
  next period.

Cache-aside: lookup() tries memory, then Vercel (a Vercel hit is copied into memory). On a miss the
caller computes the value and set() writes it to both. Vercel errors count as misses: the cache may
make a request faster, never make it fail.

Keys are immutable facts (a commit SHA, a package version) plus CODE_VERSION, a hash of the code that
computes the values. Vercel's cache survives deploys, so changed analysis code must not read old results.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import os
import threading
import time
import zlib
from collections import OrderedDict
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from typing import Generic, Literal, Protocol, TypeVar

from pydantic import BaseModel
from vercel.cache import get_cache
from vercel.cache.context import get_context

from sourcehack2026.models import Analysis, ExpandedPackage, FunctionDoc, SourceFile

log = logging.getLogger(__name__)

V = TypeVar("V")
M = TypeVar("M", bound=BaseModel)
Source = Literal["memory", "vercel", "computed"]

MINUTE, DAY = 60, 86_400
VERCEL_MAX_ITEM_BYTES = 2_000_000  # Vercel doesn't store larger items


def _code_version() -> str:
    """Changes whenever the code or the parser that computes cached values changes."""
    backend = Path(__file__).resolve().parent.parent
    paths = sorted(p for p in (backend / "analysis").rglob("*.py") if "tests" not in p.parts)
    paths += [backend / "sourcehack2026" / "models.py", backend / "api" / "utils.py", backend / "api" / "sources.py"]
    digest = hashlib.sha256()
    try:
        for path in paths:
            digest.update(path.relative_to(backend).as_posix().encode())
            digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
        for package in ("tree-sitter", "tree-sitter-c-sharp", "tree-sitter-language-pack"):
            digest.update(f"{package}=={version(package)}".encode())
    except OSError:  # source files not shipped: fall back to one cache per deployment
        return os.environ.get("VERCEL_DEPLOYMENT_ID", "dev")
    return digest.hexdigest()[:12]


CODE_VERSION = _code_version()


class LRUCache(Generic[V]):
    """Least-recently-used eviction, bounded by entry count and by total size (sizes the caller gives).

    An entry may also expire after `ttl` seconds. Expired entries are dropped when looked up.
    """

    def __init__(self, max_entries: int, max_bytes: int):
        self.max_entries, self.max_bytes = max_entries, max_bytes
        self._entries: OrderedDict[str, tuple[V, int, float | None]] = OrderedDict()  # oldest use first
        self._bytes = 0
        self._lock = threading.Lock()  # requests may be served from several threads

    def get(self, key: str) -> V | None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            value, _, expires = entry
            if expires is not None and time.monotonic() >= expires:
                self._remove(key)
                return None
            self._entries.move_to_end(key)  # now the most recently used
            return value

    def set(self, key: str, value: V, size: int = 0, ttl: float | None = None) -> None:
        with self._lock:
            if key in self._entries:
                self._remove(key)
            if size > self.max_bytes:  # would push out everything and still not fit
                return
            self._entries[key] = (value, size, None if ttl is None else time.monotonic() + ttl)
            self._bytes += size
            while len(self._entries) > self.max_entries or self._bytes > self.max_bytes:
                self._remove(next(iter(self._entries)))  # the least recently used

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._bytes = 0

    def keys(self) -> list[str]:
        """Least recently used first. Doesn't count as a use."""
        with self._lock:
            return list(self._entries)

    @property
    def size(self) -> int:
        return self._bytes

    def _remove(self, key: str) -> None:
        _, size, _ = self._entries.pop(key)
        self._bytes -= size


class Remote(Protocol):
    def get(self, key: str) -> str | None: ...
    def set(self, key: str, value: str, ttl: int, name: str) -> None: ...


class VercelRuntimeCache:
    """Vercel's runtime cache, through the vercel-cache package, where Vercel provides one.

    Elsewhere (local runs, tests) vercel-cache would fall back to an unbounded dict in memory, which
    would hide the LRU in front of it, so this layer switches itself off instead. The check mirrors
    vercel-cache 0.9: a cache in the request context, or RUNTIME_CACHE_ENDPOINT and RUNTIME_CACHE_HEADERS.
    vercel-cache prints Vercel's errors and returns None, so a failing call is a miss.
    """

    def __init__(self, namespace: str):
        self._client = get_cache(namespace=namespace)  # keys become namespace$sha256(key)
        self._reported: bool | None = None

    def available(self) -> bool:
        on = get_context().cache is not None or bool(
            os.getenv("RUNTIME_CACHE_ENDPOINT") and os.getenv("RUNTIME_CACHE_HEADERS"))
        if on != self._reported:
            log.info("Vercel runtime cache %s", "available" if on else "unavailable: memory cache only")
            self._reported = on
        return on

    def get(self, key: str) -> str | None:
        if not self.available():
            return None
        value = self._client.get(key)
        return value if isinstance(value, str) else None

    def set(self, key: str, value: str, ttl: int, name: str) -> None:
        if self.available():
            self._client.set(key, value, {"ttl": ttl, "name": name})  # name labels it in Vercel's dashboard


class TieredCache(Generic[M]):
    """Pydantic models in memory (LRU), then in Vercel's cache as zlib-compressed JSON."""

    def __init__(self, name: str, model: type[M], *, max_entries: int, max_bytes: int, ttl: int,
                 remote: Remote | None):
        self.name, self.model, self.ttl, self.remote = name, model, ttl, remote
        # Sizes are JSON bytes. The live objects take about 4.4x that (uap-csharp: 5.4 MB JSON, 24 MB in memory).
        self.memory: LRUCache[M] = LRUCache(max_entries, max_bytes)

    def lookup(self, key: str) -> tuple[M | None, Source | None]:
        full = self._key(key)
        value = self.memory.get(full)
        if value is not None:
            return value, "memory"
        if self.remote is None:
            return None, None
        try:
            stored = self.remote.get(full)
            if stored is None:
                return None, None
            raw = zlib.decompress(base64.b64decode(stored))
            value = self.model.model_validate_json(raw)
        except Exception:
            log.warning("%s cache: unreadable entry for %s, treated as a miss", self.name, key, exc_info=True)
            return None, None
        self.memory.set(full, value, len(raw), self.ttl)
        return value, "vercel"

    def get(self, key: str) -> M | None:
        return self.lookup(key)[0]

    def set(self, key: str, value: M, ttl: int | None = None) -> None:
        full, ttl = self._key(key), ttl or self.ttl
        raw = value.model_dump_json().encode()
        self.memory.set(full, value, len(raw), ttl)
        if self.remote is None:
            return
        stored = base64.b64encode(zlib.compress(raw, 6)).decode("ascii")
        if len(stored) > VERCEL_MAX_ITEM_BYTES:
            log.info("%s cache: %s is %d bytes compressed, over Vercel's 2 MB limit: kept in memory only",
                     self.name, key, len(stored))
            return
        try:
            self.remote.set(full, stored, ttl, self.name)
        except Exception:
            log.warning("%s cache: couldn't write %s to Vercel", self.name, key, exc_info=True)

    def get_or_compute(self, key: str, compute: Callable[[], M],
                       ttl: Callable[[M], int | None] | None = None) -> tuple[M, Source]:
        """Cache-aside. `compute` runs on a miss; if it raises, nothing is cached. `ttl` may shorten an entry's life."""
        value, source = self.lookup(key)
        if value is not None:
            return value, source
        value = compute()
        self.set(key, value, ttl(value) if ttl else None)
        return value, "computed"

    def _key(self, key: str) -> str:
        return f"{self.name}:{CODE_VERSION}:{key}"


VERCEL = _VERCEL = VercelRuntimeCache(namespace="sourcehack2026")  # on Hobby, all of a team's projects share one cache

# Together at most 104 MB of JSON, about 460 MB in memory: inside a Vercel function's 2 GB.
# Analyses by "owner/repo@sha". A commit never changes; failures inside it may pass (see views.py).
ANALYSES: TieredCache[Analysis] = TieredCache(
    "analysis", Analysis, max_entries=16, max_bytes=48_000_000, ttl=7 * DAY, remote=_VERCEL)
# Parsed libraries by "name@version", shared by every repository that uses them.
PACKAGES: TieredCache[ExpandedPackage] = TieredCache(
    "package", ExpandedPackage, max_entries=32, max_bytes=16_000_000, ttl=30 * DAY, remote=_VERCEL)
# Docs by the hash of their evidence (analysis/docs.py), not by commit: unchanged evidence keeps its doc.
DOCS: TieredCache[FunctionDoc] = TieredCache(
    "doc", FunctionDoc, max_entries=512, max_bytes=16_000_000, ttl=30 * DAY, remote=_VERCEL)
# Source files by "owner/repo@commit:path", read when building evidence.
SOURCES: TieredCache[SourceFile] = TieredCache(
    "source", SourceFile, max_entries=256, max_bytes=24_000_000, ttl=30 * DAY, remote=_VERCEL)
