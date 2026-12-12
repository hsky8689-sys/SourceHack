from unittest import TestCase, mock

from api import cache
from api.cache import LRUCache, TieredCache, VercelRuntimeCache
from sourcehack2026.models import PackageExpansion


def report(n: int) -> PackageExpansion:
    return PackageExpansion(package=f"P{n}", version="1.0.0", status="expanded", reason="test")


class LRUTest(TestCase):
    def test_evicts_the_least_recently_used(self):
        lru = LRUCache(max_entries=2, max_bytes=100)
        lru.set("a", 1)
        lru.set("b", 2)
        self.assertEqual(lru.get("a"), 1)  # "a" is now the most recently used
        lru.set("c", 3)
        self.assertEqual(lru.keys(), ["a", "c"])
        self.assertIsNone(lru.get("b"))

    def test_evicts_until_the_size_fits(self):
        lru = LRUCache(max_entries=10, max_bytes=100)
        for key in "abc":
            lru.set(key, key, size=40)  # a, b fit; c pushes out a
        self.assertEqual((lru.keys(), lru.size), (["b", "c"], 80))
        lru.set("d", "d", size=90)       # pushes out both
        self.assertEqual((lru.keys(), lru.size), (["d"], 90))

    def test_too_large_for_the_whole_cache_is_not_kept(self):
        lru = LRUCache(max_entries=10, max_bytes=100)
        lru.set("a", "a", size=50)
        lru.set("big", "big", size=101)
        self.assertEqual((lru.keys(), lru.size), (["a"], 50))  # and nothing was evicted for it

    def test_replacing_a_key_replaces_its_size(self):
        lru = LRUCache(max_entries=10, max_bytes=100)
        lru.set("a", 1, size=60)
        lru.set("a", 2, size=10)
        self.assertEqual((lru.get("a"), lru.size), (2, 10))

    def test_entries_expire(self):
        lru = LRUCache(max_entries=10, max_bytes=100)
        with mock.patch("api.cache.time.monotonic", return_value=1000.0):
            lru.set("a", 1, size=5, ttl=60)
            lru.set("b", 2, size=5)
        with mock.patch("api.cache.time.monotonic", return_value=1059.0):
            self.assertEqual(lru.get("a"), 1)
        with mock.patch("api.cache.time.monotonic", return_value=1060.0):
            self.assertIsNone(lru.get("a"))
            self.assertEqual((lru.keys(), lru.size), (["b"], 5))


class FakeRemote:
    """Vercel's runtime cache as a dict. `broken` makes every call raise, like a network error."""

    def __init__(self, broken: bool = False):
        self.items: dict[str, str] = {}
        self.writes: list[tuple[str, int, str]] = []
        self.reads = 0
        self.broken = broken

    def get(self, key):
        self.reads += 1
        if self.broken:
            raise ConnectionError("runtime cache unreachable")
        return self.items.get(key)

    def set(self, key, value, ttl, name):
        if self.broken:
            raise ConnectionError("runtime cache unreachable")
        self.items[key] = value
        self.writes.append((key, ttl, name))


class TieredCacheTest(TestCase):
    def make(self, remote):
        return TieredCache("test", PackageExpansion, max_entries=2, max_bytes=1_000_000, ttl=3600, remote=remote)

    def test_cache_aside(self):
        remote = FakeRemote()
        tiers = self.make(remote)
        compute = mock.Mock(return_value=report(1))
        self.assertEqual(tiers.get_or_compute("k", compute), (report(1), "computed"))
        self.assertEqual(tiers.get_or_compute("k", compute), (report(1), "memory"))
        compute.assert_called_once()
        self.assertEqual(remote.reads, 1)  # the memory hit never reached Vercel
        self.assertEqual(remote.writes, [(f"test:{cache.CODE_VERSION}:k", 3600, "test")])

    def test_vercel_hit_after_memory_lost_it(self):
        remote = FakeRemote()
        tiers = self.make(remote)
        tiers.set("k", report(1))
        tiers.memory.clear()  # a cold start, or evicted
        self.assertEqual(tiers.lookup("k"), (report(1), "vercel"))
        self.assertEqual(tiers.lookup("k"), (report(1), "memory"))  # copied back into memory

    def test_another_instance_shares_vercel(self):
        remote = FakeRemote()
        self.make(remote).set("k", report(1))
        self.assertEqual(self.make(remote).lookup("k"), (report(1), "vercel"))

    def test_vercel_errors_are_misses(self):
        tiers = self.make(FakeRemote(broken=True))
        with self.assertLogs("api.cache", "WARNING") as logs:
            self.assertEqual(tiers.get_or_compute("k", lambda: report(1)), (report(1), "computed"))
        self.assertEqual(len(logs.records), 2)  # the read and the write
        self.assertEqual(tiers.lookup("k"), (report(1), "memory"))

    def test_unreadable_vercel_entry_is_a_miss(self):
        remote = FakeRemote()
        tiers = self.make(remote)
        remote.items[f"test:{cache.CODE_VERSION}:k"] = "not base64 zlib json"
        with self.assertLogs("api.cache", "WARNING"):
            self.assertEqual(tiers.get_or_compute("k", lambda: report(2)), (report(2), "computed"))

    def test_a_failed_compute_caches_nothing(self):
        remote = FakeRemote()
        tiers = self.make(remote)
        with self.assertRaises(TimeoutError):
            tiers.get_or_compute("k", mock.Mock(side_effect=TimeoutError))
        self.assertEqual((tiers.memory.keys(), remote.items), ([], {}))

    def test_over_vercels_item_limit_stays_in_memory(self):
        remote = FakeRemote()
        tiers = self.make(remote)
        with mock.patch("api.cache.VERCEL_MAX_ITEM_BYTES", 10):
            tiers.set("k", report(1))
        self.assertEqual(remote.items, {})
        self.assertEqual(tiers.lookup("k"), (report(1), "memory"))

    def test_shorter_ttl_for_some_values(self):
        remote = FakeRemote()
        tiers = self.make(remote)
        tiers.get_or_compute("k", lambda: report(1), ttl=lambda value: 600)
        self.assertEqual(remote.writes[0][1], 600)

    def test_new_code_doesnt_read_old_results(self):
        remote = FakeRemote()
        tiers = self.make(remote)
        tiers.set("k", report(1))
        with mock.patch("api.cache.CODE_VERSION", "after-a-change"):
            self.assertEqual(tiers.lookup("k"), (None, None))


class VercelRuntimeCacheTest(TestCase):
    def test_off_outside_vercel(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            vercel = VercelRuntimeCache(namespace="test")
            vercel._client = mock.Mock()
            self.assertFalse(vercel.available())
            self.assertIsNone(vercel.get("k"))
            vercel.set("k", "v", 60, "test")
            vercel._client.get.assert_not_called()
            vercel._client.set.assert_not_called()

    def test_on_where_vercel_sets_the_endpoint(self):
        env = {"RUNTIME_CACHE_ENDPOINT": "https://cache.invalid/", "RUNTIME_CACHE_HEADERS": "{}"}
        with mock.patch.dict("os.environ", env, clear=True):
            vercel = VercelRuntimeCache(namespace="test")
            vercel._client = mock.Mock(**{"get.return_value": "stored"})
            self.assertEqual(vercel.get("k"), "stored")
            vercel.set("k", "v", 60, "analysis")
            vercel._client.set.assert_called_once_with("k", "v", {"ttl": 60, "name": "analysis"})
