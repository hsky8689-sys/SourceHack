import io
import json
import zipfile
from unittest import mock

from django.test import SimpleTestCase

from api.utils import MAX_FILE_BYTES, get_zipball_content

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
        self.assertEqual(sorted(repo.files), [
            "Directory.Packages.props",
            "src/Demo/Demo.csproj",
            "src/Demo/Migrations/README.cs",
            "src/Demo/Services/S.cs",
        ])
        self.assertEqual(repo.files["src/Demo/Services/S.cs"], SERVICE)

    def test_counts_skipped_files_by_reason(self):
        repo = get_zipball_content(make_zipball(REPO))
        self.assertEqual(repo.skipped, {
            "not a C# or project file": 2,
            "build output or tooling": 2,
            "generated code": 3,
            "too large": 1,
        })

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
    def post(self, fetched: bytes):
        body = {"repo_url": "https://github.com/octo/demo", "branch": "main"}
        with mock.patch("api.views.fetch_github_zipball", return_value=fetched) as fetch:
            response = self.client.post("/api/analysis", json.dumps(body), content_type="application/json")
        fetch.assert_called_once_with("octo", "demo", "main")
        return response

    def test_runs_the_extractor_on_the_repository(self):
        response = self.post(make_zipball(REPO))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["repo"], "octo/demo")
        self.assertEqual(data["commit"], SHA)
        # S.cs: class S, method M; README.cs has no declarations.
        # Calls: new HttpClient(), c.Dispose(). HttpClient is .NET's own, so both are unresolved.
        self.assertEqual(data["counts"], {
            "files": 4, "symbols": 2, "call_sites": 2,
            "edges": {"resolved": 0, "heuristic": 0, "unresolved": 2},
            "registrations": 0, "entry_points": 0, "recursive": 0, "library_symbols": 0,
        })
        self.assertEqual(data["packages"], [])  # Demo.csproj references no packages: no network calls
        self.assertEqual(data["skipped"]["generated code"], 3)
        self.assertEqual(data["files_with_errors"], [])

    def test_github_error_page_is_a_502(self):
        response = self.post(b'{"message": "API rate limit exceeded"}')
        self.assertEqual(response.status_code, 502)
