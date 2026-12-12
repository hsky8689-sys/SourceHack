import json
from unittest import mock

from django.test import SimpleTestCase, override_settings

from api.budget import Budget
from api.cache import ANALYSES, DOCS, SOURCES
from api.docs import BUDGET
from api import llm
from api.llm import LLMUnavailable
from api.test_cache import FakeRemote
from api.tests import SHA, make_zipball

FILES = {
    "App/Info.cs": b"""namespace App;
public class InfoService
{
    public string Describe(string ua)
    {
        foreach (var part in ua.Split(',')) part.Run();
        return Lookup.Find(ua.Trim());
    }
}
""",
}
DESCRIBE = "App.InfoService.Describe(string)"


class BudgetTest(SimpleTestCase):
    def test_per_repository_then_in_total(self):
        budget = Budget(remote=None)
        self.assertEqual(budget.spend("a/x", per_repo=2, total=3)[1]["repo_left"], 1)
        self.assertTrue(budget.spend("a/x", per_repo=2, total=3)[0])
        allowed, info = budget.spend("A/X", per_repo=2, total=3)  # same repository, any case
        self.assertEqual((allowed, info["limit"]), (False, "repository"))
        self.assertTrue(budget.spend("b/y", per_repo=2, total=3)[0])
        allowed, info = budget.spend("c/z", per_repo=2, total=3)
        self.assertEqual((allowed, info["limit"]), (False, "total"))
        self.assertTrue(info["resets"].endswith("T00:00:00Z"))

    def test_instances_share_counts_through_vercel(self):
        remote = FakeRemote()
        Budget(remote).spend("a/x", per_repo=1, total=10)
        self.assertFalse(Budget(remote).spend("a/x", per_repo=1, total=10)[0])  # another instance, same day

    def test_a_broken_vercel_cache_falls_back_to_memory(self):
        budget = Budget(FakeRemote(broken=True))
        self.assertTrue(budget.spend("a/x", per_repo=1, total=10)[0])
        self.assertFalse(budget.spend("a/x", per_repo=1, total=10)[0])


@override_settings(LLM_FAKE=True, DOCS_PER_REPO_PER_DAY=5, DOCS_PER_DAY=50)
class DocsViewTest(SimpleTestCase):
    def setUp(self):
        for cache in (ANALYSES, DOCS, SOURCES):
            cache.memory.clear()
        BUDGET.clear()
        BUDGET.remote = None
        patcher = mock.patch("api.docs.file_text", side_effect=lambda owner, repo, ref, path: FILES[path].decode())
        self.file_text = patcher.start()
        self.addCleanup(patcher.stop)

    def post(self, files=FILES, commit=SHA, **body):
        body = {"repo_url": "https://github.com/octo/demo", "commit": commit, "function_id": DESCRIBE, **body}
        with mock.patch("api.views.fetch_github_zipball", return_value=make_zipball(files, comment=commit)):
            return self.client.post("/api/docs", json.dumps(body), content_type="application/json")

    def test_writes_a_cited_doc_then_serves_it_from_the_cache(self):
        first = self.post(level=3)
        self.assertEqual(first.status_code, 200)
        data = first.json()
        self.assertEqual((data["level"], data["level_name"], data["cache"], data["model"]), (3, "developer", "computed", "fake"))
        self.assertEqual(data["claims"][0]["evidence_ids"], ["E1"])
        self.assertEqual(data["example"]["steps"][0]["line"], 4)  # the fake LLM's step: the first numbered line
        self.assertEqual([e["kind"] for e in data["evidence"]], ["code", "unknown"])  # part.Run; string and Lookup are low level
        self.assertEqual(data["budget"]["repo_left"], 4)
        again = self.post(level=3).json()
        self.assertEqual((again["cache"], again["budget"]), ("memory", None))  # free: no budget spent
        self.file_text.assert_called_once()  # the source file was read once

    def test_fresh_writes_a_new_doc_spends_the_budget_and_replaces_the_cached_one(self):
        self.post(level=3)
        with mock.patch("api.docs.generate_json", wraps=llm.generate_json) as spy:
            fresh = self.post(level=3, fresh=True).json()
        self.assertEqual((fresh["cache"], fresh["budget"]["repo_left"]), ("computed", 3))
        self.assertEqual(spy.call_args.kwargs["temperature"], 0.8)  # more variety than a first doc
        self.assertEqual(self.post(level=3).json()["cache"], "memory")  # the new doc is the cached one now
        self.assertEqual(self.post(level=3, fresh="yes").status_code, 400)

    def test_a_new_commit_with_the_same_evidence_keeps_the_doc(self):
        self.post(level=2)
        other = dict(FILES, **{"App/Other.cs": b"namespace App; public class Other { void X() { } }"})
        self.assertEqual(self.post(files=other, commit="b" * 40, level=2).json()["cache"], "memory")

    @override_settings(DOCS_PER_REPO_PER_DAY=1)
    def test_over_budget_is_a_429_but_written_docs_still_load(self):
        self.assertEqual(self.post(level=1).status_code, 200)
        response = self.post(level=2)
        self.assertEqual(response.status_code, 429)
        self.assertIn("this repository", response.json()["message"])
        self.assertEqual(self.post(level=1).json()["cache"], "memory")

    def test_gemini_failures_are_a_502_and_spend_nothing_twice(self):
        with mock.patch("api.docs.generate_json", side_effect=LLMUnavailable("quota")):
            self.assertEqual(self.post().status_code, 502)
        with mock.patch("api.docs.generate_json", return_value='{"not": "the schema"}'):
            self.assertEqual(self.post().status_code, 502)
        self.assertEqual(self.post().json()["cache"], "computed")  # nothing bad was cached

    def test_a_doc_with_nothing_verified_is_not_kept(self):
        reply = json.dumps({"claims": [{"section": "description", "text": "Uses Redis.", "evidence_ids": ["E1"],
                                        "symbols": ["Redis"]}]})
        with mock.patch("api.docs.generate_json", return_value=reply):
            data = self.post().json()
        self.assertEqual((data["claims"], [c["text"] for c in data["unverified"]]), ([], ["Uses Redis."]))
        self.assertEqual(self.post().json()["cache"], "computed")

    def test_bad_requests(self):
        self.assertEqual(self.post(level=6).status_code, 400)
        self.assertEqual(self.post(level="3").status_code, 400)
        self.assertEqual(self.post(function_id="App.InfoService").status_code, 400)  # a class, not a function
        self.assertEqual(self.post(function_id="App.Nope()").status_code, 400)


@override_settings(LLM_FAKE=True, DOCS_PER_REPO_PER_DAY=5, DOCS_PER_DAY=50)
class DebugGenerateGuardTest(SimpleTestCase):
    """Temporary (remove with the guard): with DEBUG on, the LLM runs only for "generate_response": true."""

    setUp, post = DocsViewTest.setUp, DocsViewTest.post  # the same fixtures, without running its tests again

    @override_settings(DEBUG=True)
    def test_without_the_flag_only_cached_docs_are_served_and_nothing_is_spent(self):
        with mock.patch("api.docs.generate_json", wraps=llm.generate_json) as spy:
            refused = self.post(level=3)
            self.assertEqual(refused.status_code, 403)
            self.assertEqual(refused.json()["code"], "generate_response_required")
            spy.assert_not_called()
            written = self.post(level=3, generate_response=True).json()
        self.assertEqual((written["cache"], written["budget"]["repo_left"]), ("computed", 4))  # the 403 cost nothing
        self.assertEqual(self.post(level=3).json()["cache"], "memory")  # a written doc loads without the flag

    @override_settings(DEBUG=True)
    def test_a_fresh_doc_needs_the_flag_too(self):
        self.post(level=3, generate_response=True)
        self.assertEqual(self.post(level=3, fresh=True).status_code, 403)
        self.assertEqual(self.post(level=3, fresh=True, generate_response=True).json()["cache"], "computed")

    @override_settings(DEBUG=False)
    def test_without_debug_no_flag_is_needed(self):
        self.assertEqual(self.post(level=3).json()["cache"], "computed")

    def test_the_flag_must_be_true_or_false(self):
        self.assertEqual(self.post(generate_response="true").status_code, 400)
