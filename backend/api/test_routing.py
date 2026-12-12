import json
from datetime import datetime, timezone
from unittest import mock

from django.test import SimpleTestCase, override_settings

from analysis.routing import Tier
from api import llm
from api.cache import ANALYSES, DOCS, SOURCES
from api.docs import BUDGET, QUOTA
from api.llm import LLMUnavailable, RateLimited, rate_limited
from api.quota import QuotaTracker, next_pacific_midnight, pacific_day
from api.routing import ModelSpec, chain, thinking
from api.test_cache import FakeRemote
from api.test_docs import DESCRIBE, FILES
from api.tests import SHA, make_zipball

NOON_UTC = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc).timestamp()  # 04:00 in California


def google_429(quota_id: str, delay: str | None = None) -> Exception:
    """What the SDK raises on a 429: a status code and the JSON error body."""
    details = [{"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": quota_id}]}]
    if delay:
        details.append({"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay})
    error = Exception("429 RESOURCE_EXHAUSTED")
    error.status_code = 429
    error.body = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "details": details}}
    return error


class RateLimitedTest(SimpleTestCase):
    def test_a_daily_quota(self):
        e = rate_limited("m", google_429("GenerateRequestsPerDayPerProjectPerModel-FreeTier"))
        self.assertEqual((e.model, e.per_day, e.retry_after), ("m", True, None))

    def test_a_per_minute_quota_with_its_retry_delay(self):
        e = rate_limited("m", google_429("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "17s"))
        self.assertEqual((e.per_day, e.retry_after), (False, 17.0))

    def test_the_interactions_api_body(self):
        error = Exception("429")
        error.status_code = 429
        error.body = {"error": {"message": "Rate limit exceeded for model gemini-3.8-flash (limit: 20 requests per "
                                           "day on Free Tier). Please retry in 20h53m31s or upgrade your tier at "
                                           "https://ai.dev/rate-limit.", "code": "too_many_requests"}}
        e = rate_limited("gemini-3.8-flash", error)
        self.assertEqual((e.per_day, e.retry_after), (True, 20 * 3600 + 53 * 60 + 31))

    def test_other_errors_are_not_rate_limits(self):
        error = Exception("400 INVALID_ARGUMENT")
        error.status_code = 400
        self.assertIsNone(rate_limited("m", error))
        self.assertIsNone(rate_limited("m", TimeoutError("read timed out")))


class ChainTest(SimpleTestCase):
    def test_each_tier_starts_with_its_own_model(self):
        self.assertEqual([m.id for m in chain(Tier.SMALL)][0], "gemini-3.5-flash-lite")
        self.assertEqual([m.id for m in chain(Tier.LARGE)][0], "gemini-4-hydrogen")

    def test_minimal_thinking_becomes_low_where_it_is_an_error(self):
        self.assertEqual(thinking(Tier.SMALL, "gemini-3.5-flash-lite"), "minimal")
        self.assertEqual(thinking(Tier.SMALL, "gemini-3.8-flash"), "low")
        self.assertEqual(thinking(Tier.SMALL, "gemini-4-hydrogen"), "low")
        self.assertEqual(thinking(Tier.LARGE, "gemini-4-hydrogen"), "medium")

    @override_settings(GEMINI_FORCE_MODEL="gemini-4-hydrogen")
    def test_a_forced_model_replaces_every_chain(self):
        self.assertEqual([m.id for m in chain(Tier.SMALL)], ["gemini-4-hydrogen"])


class QuotaTrackerTest(SimpleTestCase):
    def test_requests_a_day_stop_at_90_percent(self):
        quota, spec = QuotaTracker(None), ModelSpec("m", rpd=10)
        for _ in range(9):
            self.assertTrue(quota.has_room(spec, 100, NOON_UTC))
            quota.count(spec, 100, NOON_UTC)
        self.assertFalse(quota.has_room(spec, 100, NOON_UTC))

    def test_a_minute_limit_frees_up_the_next_minute(self):
        quota, spec = QuotaTracker(None), ModelSpec("m", rpm=10, tpm=1_000)
        quota.count(spec, 800, NOON_UTC)
        self.assertTrue(quota.has_room(spec, 100, NOON_UTC))
        self.assertFalse(quota.has_room(spec, 200, NOON_UTC))  # 800 + 200 tokens is over 90 % of 1,000
        self.assertTrue(quota.has_room(spec, 200, NOON_UTC + 60))

    def test_unknown_limits_only_stop_on_a_block(self):
        quota, spec = QuotaTracker(None), ModelSpec("m")
        for _ in range(1_000):
            quota.count(spec, 10_000, NOON_UTC)
        self.assertTrue(quota.has_room(spec, 10_000, NOON_UTC))
        quota.block("m", NOON_UTC + 30, NOON_UTC)
        self.assertFalse(quota.has_room(spec, 1, NOON_UTC + 29))
        self.assertTrue(quota.has_room(spec, 1, NOON_UTC + 31))

    def test_days_are_pacific_like_googles(self):
        before = datetime(2026, 12, 13, 7, 59, tzinfo=timezone.utc).timestamp()  # 23:59 in California
        self.assertEqual(pacific_day(before), "2026-12-12")
        self.assertEqual(pacific_day(before + 120), "2026-12-13")
        self.assertEqual(next_pacific_midnight(NOON_UTC), datetime(2026, 12, 13, 8, 0, tzinfo=timezone.utc).timestamp())
        summer = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc).timestamp()
        self.assertEqual(next_pacific_midnight(summer), datetime(2026, 7, 2, 7, 0, tzinfo=timezone.utc).timestamp())

    def test_instances_share_counts_through_vercel(self):
        remote, spec = FakeRemote(), ModelSpec("m", rpd=2)
        QuotaTracker(remote).count(spec, 1, NOON_UTC)
        self.assertFalse(QuotaTracker(remote).has_room(spec, 1, NOON_UTC))  # another instance
        QuotaTracker(remote).block("m", NOON_UTC + 60, NOON_UTC)
        self.assertGreater(QuotaTracker(remote).blocked_until("m", NOON_UTC), NOON_UTC)

    def test_a_broken_vercel_cache_falls_back_to_memory(self):
        quota, spec = QuotaTracker(FakeRemote(broken=True)), ModelSpec("m", rpd=2)
        quota.count(spec, 1, NOON_UTC)
        self.assertFalse(quota.has_room(spec, 1, NOON_UTC))


def answer(system, user, schema, **kwargs):
    return llm._fake(user, schema)


@override_settings(LLM_FAKE=False, DOCS_PER_REPO_PER_DAY=5, DOCS_PER_DAY=50, GEMINI_FORCE_MODEL="")
class RoutedDocsTest(SimpleTestCase):
    """The docs view with routing on: generate_json is replaced, so nothing reaches Gemini."""

    def setUp(self):
        for cache in (ANALYSES, DOCS, SOURCES):
            cache.memory.clear()
        for counter in (BUDGET, QUOTA):
            counter.clear()
            counter.remote = None
        patcher = mock.patch("api.docs.file_text", side_effect=lambda owner, repo, ref, path: FILES[path].decode())
        patcher.start()
        self.addCleanup(patcher.stop)

    def post(self, **body):
        body = {"repo_url": "https://github.com/octo/demo", "commit": SHA, "function_id": DESCRIBE, "level": 1, **body}
        with mock.patch("api.views.fetch_github_zipball", return_value=make_zipball(FILES, comment=SHA)):
            return self.client.post("/api/docs", json.dumps(body), content_type="application/json")

    def gemini(self, *outcomes):
        """Replaces Gemini: each call takes the next outcome, an exception to raise or None to answer."""
        outcomes = list(outcomes)

        def call(system, user, schema, **kwargs):
            outcome = outcomes.pop(0)
            if outcome is not None:
                raise outcome
            return answer(system, user, schema)
        return mock.patch("api.docs.generate_json", side_effect=call)

    def test_a_daily_429_moves_on_and_blocks_the_model_until_midnight_pacific(self):
        with self.gemini(RateLimited("gemini-3.5-flash-lite", True, None, "per day"), None) as spy:
            data = self.post().json()
        self.assertEqual(data["model"], "gemini-3.1-flash-lite")  # a small doc: the SMALL chain's second model
        self.assertEqual([c.kwargs["model"] for c in spy.call_args_list], ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"])
        self.assertEqual([c.kwargs["thinking_level"] for c in spy.call_args_list], ["minimal", "minimal"])
        self.assertGreater(QUOTA.blocked_until("gemini-3.5-flash-lite") - datetime.now().timestamp(), 60)
        with self.gemini(None) as spy:
            self.post(level=2)  # a new doc: the blocked model isn't even tried
        self.assertEqual(spy.call_args.kwargs["model"], "gemini-3.1-flash-lite")

    def test_a_per_minute_429_blocks_for_its_retry_delay(self):
        with self.gemini(RateLimited("gemini-3.5-flash-lite", False, 17, "per minute"), None):
            self.post()
        left = QUOTA.blocked_until("gemini-3.5-flash-lite") - datetime.now().timestamp()
        self.assertTrue(10 < left <= 17, left)

    def test_when_every_model_is_out_it_is_a_429_and_costs_the_repo_nothing(self):
        out = [RateLimited(m, True, None, "per day") for m in ("a", "b", "c")]
        with self.gemini(*out):
            response = self.post()
        self.assertEqual(response.status_code, 429)
        self.assertIn("out of free quota", response.json()["message"])
        QUOTA.clear()
        with self.gemini(None):
            self.assertEqual(self.post().json()["budget"]["repo_left"], 4)  # the failed doc was refunded

    def test_other_errors_fail_without_trying_the_next_model(self):
        with self.gemini(LLMUnavailable("timeout"), None) as spy:
            self.assertEqual(self.post().status_code, 502)
        self.assertEqual(spy.call_count, 1)

    def test_a_cached_doc_is_reused_whichever_model_wrote_it(self):
        with self.gemini(RateLimited("gemini-3.5-flash-lite", True, None, "per day"), None):
            self.post()
        QUOTA.clear()  # the chain would now pick the first model again
        with self.gemini() as spy:
            self.assertEqual(self.post().json()["cache"], "memory")
        spy.assert_not_called()

    def test_the_quota_endpoint_shows_counts_and_blocks(self):
        with self.gemini(RateLimited("gemini-3.5-flash-lite", True, None, "per day"), None):
            self.post()
        models = {m["model"]: m for m in self.client.get("/api/quota").json()["models"]}
        self.assertEqual(models["gemini-3.1-flash-lite"]["today"], 1)
        self.assertFalse(models["gemini-3.5-flash-lite"]["available"])
        self.assertIsNotNone(models["gemini-3.5-flash-lite"]["blocked_until"])
        self.assertTrue(models["gemini-4-hydrogen"]["available"])
