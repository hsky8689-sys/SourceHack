import io
import json
import zipfile
from unittest import mock

from django.test import SimpleTestCase, override_settings

from api.cache import ANALYSES, PACKAGES
from api.utils import MAX_FILE_BYTES, GitHubUnavailable, get_zipball_content, resolve_commit

SHA = "1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d7e8f9a0b"
TOP = "octo-demo-1a2b3c4/"


def make_zipball(files: dict[str, bytes], comment: str = SHA) -> bytes:
    """A zip laid out like GitHub's: one top folder, the commit SHA as the comment."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(TOP, b"")
        for path, data in files.items():
            archive.writestr(TOP + path, data)
        archive.comment = comment.encode()
    return buffer.getvalue()


SERVICE = b"namespace Demo; public class S { public void M() { var c = new HttpClient(); c.Dispose(); } }"
REPO = {
    "src/Demo/Services/S.cs": SERVICE,
    "src/Demo/Demo.csproj": b"<Project />",
    "Directory.Packages.props": b"<Project />",
    "README.md": b"# demo",
    "src/Demo/wwwroot/site.js": b"console.log(1)",
    "src/Demo/bin/Debug/net8.0/Demo.cs": SERVICE,
    "src/Demo/obj/Debug/net8.0/Demo.GlobalUsings.g.cs": SERVICE,
    "src/Demo/Forms/Main.Designer.cs": SERVICE,
    "src/Demo/Migrations/20240101120000_Init.cs": SERVICE,
    "src/Demo/Migrations/AppDbContextModelSnapshot.cs": SERVICE,
    "src/Demo/Migrations/README.cs": b"// how we write migrations",  # not a migration: kept
    "src/Demo/Big.cs": b"//" + b"x" * MAX_FILE_BYTES,
}


class ZipballContentTest(SimpleTestCase):
    def test_keeps_sources_and_project_files_with_the_top_folder_stripped(self):
        repo = get_zipball_content(make_zipball(REPO))
        self.assertEqual(repo.languages, {  # every kept file, with its language
            "Directory.Packages.props": "csharp",
            "src/Demo/Demo.csproj": "csharp",
            "src/Demo/Migrations/README.cs": "csharp",
            "src/Demo/Services/S.cs": "csharp",
            "src/Demo/wwwroot/site.js": "javascript",  # analyzed by the generic tier
        })
        self.assertEqual(sorted(repo.files), sorted(repo.languages))
        self.assertEqual(repo.files["src/Demo/Services/S.cs"], SERVICE)

    def test_counts_skipped_files_by_reason(self):
        repo = get_zipball_content(make_zipball(REPO))
        self.assertEqual(repo.skipped, {
            "markdown (no call graph)": 1,
            "csharp build output": 2,
            "csharp generated code": 3,
            "too large": 1,
        })

    def test_census_counts_source_bytes_per_language(self):
        repo = get_zipball_content(make_zipball(REPO))
        # project files (.csproj, .props) are kept but aren't source
        self.assertEqual(repo.census, {"csharp": len(SERVICE) + len(REPO["src/Demo/Migrations/README.cs"]),
                                       "javascript": len(REPO["src/Demo/wwwroot/site.js"])})

    def test_keeps_only_the_requested_languages(self):
        # A NuGet library is downloaded for its C#: its JS mustn't count against the size limit.
        repo = get_zipball_content(make_zipball(REPO), languages={"csharp"})
        self.assertNotIn("src/Demo/wwwroot/site.js", repo.files)
        self.assertEqual(repo.skipped["javascript (not requested)"], 1)
        self.assertEqual(set(repo.census), {"csharp"})

    def test_commit_from_the_comment_or_the_top_folder(self):
        self.assertEqual(get_zipball_content(make_zipball(REPO)).commit, SHA)
        self.assertEqual(get_zipball_content(make_zipball(REPO, comment="")).commit, "1a2b3c4")

    def test_total_size_limit(self):
        with mock.patch("api.utils.MAX_TOTAL_BYTES", len(SERVICE) + 1):
            repo = get_zipball_content(make_zipball({"a/A.cs": SERVICE, "a/B.cs": SERVICE}))
        self.assertEqual(list(repo.files), ["a/A.cs"])
        self.assertEqual(repo.skipped, {"over the total size limit": 1})

    def test_not_a_zip(self):
        with self.assertRaises(zipfile.BadZipFile):
            get_zipball_content(b'{"message": "API rate limit exceeded"}')


class AnalyzeViewTest(SimpleTestCase):
    def setUp(self):
        ANALYSES.memory.clear()
        PACKAGES.memory.clear()

    def post(self, fetched: bytes | None, commit: str | Exception | None = SHA):
        """POST /api/analysis with GitHub mocked: `commit` is what the branch points to, `fetched` the zipball."""
        body = {"repo_url": "https://github.com/octo/demo", "branch": "main"}
        with mock.patch("api.views.resolve_commit", side_effect=[commit]) as resolve_commit, \
                mock.patch("api.views.fetch_github_zipball", return_value=fetched) as fetch:
            response = self.client.post("/api/analysis", json.dumps(body), content_type="application/json")
        resolve_commit.assert_called_once_with("octo", "demo", "main")
        self.downloads = fetch.call_args_list
        return response

    def test_runs_the_extractor_on_the_repository(self):
        response = self.post(make_zipball(REPO))
        self.assertEqual(self.downloads, [mock.call("octo", "demo", SHA)])  # the commit, not the branch
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["repo"], "octo/demo")
        self.assertEqual(data["commit"], SHA)
        self.assertEqual(data["cache"], "computed")
        # S.cs: class S, method M; README.cs has no declarations. site.js (generic tier): its top-level code.
        # Calls: new HttpClient(), c.Dispose(), console.log(1). None is in the parsed code: all unresolved.
        self.assertEqual(data["counts"], {
            "files": 5, "symbols": 3, "call_sites": 3,
            "edges": {"resolved": 0, "heuristic": 0, "unresolved": 3},
            "registrations": 0, "entry_points": 1, "recursive": 0, "library_symbols": 0,  # site.js's top level
        })
        self.assertEqual(data["analyzed_languages"], ["csharp", "javascript"])
        self.assertEqual(data["packages"], [])  # Demo.csproj references no packages: no network calls
        self.assertEqual(data["skipped"]["csharp generated code"], 3)
        self.assertEqual(set(data["languages"]), {"csharp", "javascript"})
        self.assertEqual(data["files_with_errors"], [])

    def test_github_error_page_is_a_502(self):
        response = self.post(b'{"message": "API rate limit exceeded"}')
        self.assertEqual(response.status_code, 502)
        self.assertEqual(self.post(make_zipball(REPO)).json()["cache"], "computed")  # the failure wasn't cached

    def test_rate_limited_before_the_download_is_a_502(self):
        response = self.post(None, commit=GitHubUnavailable("GitHub answered 403"))
        self.assertEqual(response.status_code, 502)
        self.assertEqual(self.downloads, [])

    def test_unknown_branch_is_a_404(self):
        self.assertEqual(self.post(None, commit=None).status_code, 404)
        self.assertEqual(self.downloads, [])

    def test_same_commit_again_is_served_from_memory(self):
        first = self.post(make_zipball(REPO)).json()
        second = self.post(make_zipball(REPO))
        self.assertEqual(self.downloads, [])  # only the branch -> commit lookup reached GitHub
        self.assertEqual(second.json(), {**first, "cache": "memory"})

    def test_another_package_limit_is_analyzed_again(self):
        self.post(make_zipball(REPO))
        with override_settings(MAX_PACKAGES=0):
            self.assertEqual(self.post(make_zipball(REPO)).json()["cache"], "computed")
            self.assertEqual(self.post(make_zipball(REPO)).json()["cache"], "memory")

    def test_a_new_commit_is_analyzed_again(self):
        self.post(make_zipball(REPO))
        response = self.post(make_zipball(REPO), commit="b" * 40)
        self.assertEqual(response.json()["cache"], "computed")
        self.assertEqual(response.json()["commit"], "b" * 40)


class ResolveCommitTest(SimpleTestCase):
    """GitHub's git refs API, mocked: `answers` maps a URL ending to (status, JSON body)."""

    def resolve(self, ref: str, answers: dict[str, tuple[int, object]]):
        def get(url, **kwargs):
            status, body = next((a for end, a in answers.items() if url.endswith(end)), (404, {"message": "Not Found"}))
            return mock.Mock(status_code=status, json=mock.Mock(return_value=body))
        with mock.patch("api.utils.requests.get", side_effect=get) as calls:
            result = resolve_commit("octo", "demo", ref)
        self.urls = [c.args[0].removeprefix("https://api.github.com/repos/octo/demo/git/") for c in calls.call_args_list]
        return result

    def test_branch(self):
        answers = {"ref/heads/feature/x": (200, {"object": {"type": "commit", "sha": SHA}})}
        self.assertEqual(self.resolve("feature/x", answers), SHA)
        self.assertEqual(self.urls, ["ref/heads/feature/x"])

    def test_annotated_tag(self):
        answers = {"ref/tags/v1.0": (200, {"object": {"type": "tag", "sha": "c" * 40}}),
                   "tags/" + "c" * 40: (200, {"object": {"type": "commit", "sha": SHA}})}
        self.assertEqual(self.resolve("v1.0", answers), SHA)
        self.assertEqual(self.urls, ["ref/heads/v1.0", "ref/tags/v1.0", "tags/" + "c" * 40])

    def test_a_sha_needs_no_call(self):
        self.assertEqual(self.resolve(SHA.upper(), {}), SHA)
        self.assertEqual(self.urls, [])

    def test_unknown_ref_or_repo(self):
        self.assertIsNone(self.resolve("nope", {}))

    def test_rate_limit(self):
        with self.assertRaises(GitHubUnavailable):
            self.resolve("main", {"ref/heads/main": (403, {"message": "API rate limit exceeded"})})


GAPS = {"src/S.cs": b"""namespace Demo;
public class S
{
    public void M(System.Collections.IEnumerable items) { foreach (var x in items) x.Run(); Helper(); }
    void Helper() { var c = new System.Text.StringBuilder(); c.Append(1); }
}"""}
M = "Demo.S.M(System.Collections.IEnumerable)"


class UnknownsViewTest(SimpleTestCase):
    def setUp(self):
        ANALYSES.memory.clear()

    def post(self, **body):
        body = {"repo_url": "https://github.com/octo/demo", "commit": SHA, **body}  # a SHA needs no GitHub lookup
        with mock.patch("api.views.fetch_github_zipball", return_value=make_zipball(GAPS)):
            return self.client.post("/api/unknowns", json.dumps(body), content_type="application/json")

    def test_finds_the_next_unknown_then_says_when_there_is_none(self):
        data = self.post(path=[M]).json()
        stop = data["stop"]
        self.assertEqual((data["start"], data["done"], data["commit"]), (M, False, SHA))
        self.assertEqual([step["id"] for step in data["path"]], [M, "?src/S.cs:4:86"])
        self.assertEqual((stop["name"], stop["file"], stop["line"]), ("x.Run", "src/S.cs", 4))
        self.assertEqual((stop["unknown"], stop["reason"], stop["points_into"]),
                         ("resolver", "can't tell the type of `x`", []))
        self.assertEqual(stop["via"]["resolution"], "unresolved")

        after = self.post(path=[step["id"] for step in data["path"]]).json()
        # Helper() only calls StringBuilder, which is .NET: low level
        self.assertEqual((after["start"], after["continued_after"], after["done"]), (M, "?src/S.cs:4:86", True))
        self.assertIn("Nothing unknown below", after["message"])

    def test_a_path_from_another_commit_is_a_400(self):
        response = self.post(path=[M, "Demo.S.Nope()"])
        self.assertEqual(response.status_code, 400)
        self.assertIn(SHA, response.json()["message"])

    def test_the_path_must_be_a_list_of_ids(self):
        for path in [None, [], "Demo.S.M", [1, 2]]:
            self.assertEqual(self.post(path=path).status_code, 400, path)
