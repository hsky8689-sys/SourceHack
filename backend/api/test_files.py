import json
from unittest import mock

from django.test import SimpleTestCase

from api.cache import ANALYSES, SOURCES
from api.tests import SHA, make_zipball

FILES = {
    "src/Web/Program.cs": b"""var app = WebApplication.CreateBuilder(args).Build();
app.MapGet("/ping", () => "pong");
app.Run();
""",
    "src/Web/Controllers/UsersController.cs": b"""namespace Web.Controllers;
public class UsersController : ControllerBase
{
    private readonly Helpers.Names names;
    public UsersController(Helpers.Names names) { this.names = names; }
    [HttpGet] public string Get(int id) => names.Of(id);
}
""",
    "src/Web/Helpers/Names.cs": b"""namespace Web.Helpers;
public class Names { public string Of(int id) => id.ToString(); }
""",
    "src/Web/Models/User.cs": b"namespace Web.Models; public record User(int Id);",
}


class FilesViewTest(SimpleTestCase):
    def setUp(self):
        ANALYSES.memory.clear()

    def post(self, **body):
        body = {"repo_url": "https://github.com/octo/demo", "commit": SHA, **body}
        with mock.patch("api.views.fetch_github_zipball", return_value=make_zipball(FILES)):
            return self.client.post("/api/files", json.dumps(body), content_type="application/json")

    def test_lists_files_with_their_functions_in_line_order(self):
        response = self.post()
        self.assertEqual(response.status_code, 200)
        files = {f["path"]: f["functions"] for f in response.json()["files"]}
        self.assertNotIn("src/Web/Models/User.cs", files)  # declares no function
        controller = files["src/Web/Controllers/UsersController.cs"]
        self.assertEqual([(f["kind"], f["name"]) for f in controller], [("constructor", "UsersController"), ("method", "Get")])
        self.assertEqual(controller[1]["owner"], "UsersController")
        self.assertEqual(controller[1]["parameters"], ["int id"])
        self.assertEqual(controller[1]["entry"], "controller")  # the framework calls it: no caller in the code
        self.assertIsNone(files["src/Web/Helpers/Names.cs"][0]["entry"])
        self.assertEqual((controller[0]["line"], controller[0]["end_line"]), (5, 5))  # where its code is

    def test_paths_are_sorted_and_every_id_can_be_a_root(self):
        paths = [f["path"] for f in self.post().json()["files"]]
        self.assertEqual(paths, sorted(paths, key=str.lower))
        get = next(f for f in self.post().json()["files"] if f["path"].endswith("UsersController.cs"))["functions"][1]
        with mock.patch("api.views.fetch_github_zipball", return_value=make_zipball(FILES)):
            tree = self.client.post("/api/tree", json.dumps({"repo_url": "https://github.com/octo/demo", "commit": SHA,
                                                             "root": get["id"], "depth": 3}),
                                    content_type="application/json")
        self.assertEqual(tree.status_code, 200)
        self.assertEqual(tree.json()["roots"][0]["id"], get["id"])

    def test_a_repository_that_is_not_there(self):
        with mock.patch("api.views.fetch_github_zipball", return_value=None):
            response = self.client.post("/api/files", json.dumps({"repo_url": "https://github.com/octo/demo",
                                                                  "commit": SHA}), content_type="application/json")
        self.assertGreaterEqual(response.status_code, 400)


class SourceViewTest(SimpleTestCase):
    def setUp(self):
        ANALYSES.memory.clear()
        SOURCES.memory.clear()

    def post(self, **body):
        body = {"repo_url": "https://github.com/octo/demo", "commit": SHA, **body}
        with mock.patch("api.views.fetch_github_zipball", return_value=make_zipball(FILES)), \
                mock.patch("api.docs.file_text", side_effect=lambda owner, repo, ref, path: FILES[path].decode()) as read:
            return self.client.post("/api/source", json.dumps(body), content_type="application/json"), read

    def test_serves_a_parsed_file_and_caches_it(self):
        response, read = self.post(path="src/Web/Helpers/Names.cs")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["text"], FILES["src/Web/Helpers/Names.cs"].decode())
        self.assertEqual(read.call_args.args, ("octo", "demo", SHA, "src/Web/Helpers/Names.cs"))
        _, read = self.post(path="src/Web/Helpers/Names.cs")
        read.assert_not_called()  # the second time comes from the cache

    def test_only_files_the_analysis_parsed(self):
        self.assertEqual(self.post(path="README.md")[0].status_code, 400)
        self.assertEqual(self.post(path="../../etc/passwd")[0].status_code, 400)
        self.assertEqual(self.post()[0].status_code, 400)
