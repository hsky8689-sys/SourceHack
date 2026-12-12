import json
import unittest
from unittest import mock

from django.test import SimpleTestCase

from analysis.csharp import extract, resolve
from analysis.csharp.unknowns import stop_rule
from analysis.graph import build_graph
from analysis.tree import TreeBuilder, program_functions
from sourcehack2026.models import PackageExpansion

FILES = {
    "App/Program.cs": b"""namespace App;
public class Program
{
    public static void Main(string[] args)
    {
        Service.Run(args.Length);
        Console.WriteLine("done");
    }
    static void Other() => Service.Run(1);
}
""",
    "App/Service.cs": b"""namespace App;
public static class Service
{
    public static void Run(int n)
    {
        Step(n);
        foreach (var part in Parts()) part.Go();
        DotNetEnv.Env.NoClobber().TraversePath().Load();
    }
    private static void Step(int n) { if (n > 0) Step(n - 1); }
    private static int[] Parts() => new int[0];
}
""",
}
MAIN, OTHER = "App.Program.Main(string[])", "App.Program.Other()"
DOTNETENV = PackageExpansion(package="DotNetEnv", version="3.1.1", status="skipped", reason="over the limit")


def builder(depth=4, files=FILES):
    extraction = extract(files)
    resolution = resolve(extraction)
    graph = build_graph(extraction.symbols, extraction.call_sites, resolution.edges)
    rule = stop_rule(extraction.usings, [DOTNETENV], extraction.symbols)
    return TreeBuilder(graph, {s.id: s for s in extraction.symbols}, rule, depth), extraction


def outline(node):
    """name: state [children...] — enough to compare shapes."""
    children = [outline(c) for c in node.get("children", [])]
    return (node["name"], node["state"], *([children] if children else []))


class TreeTest(unittest.TestCase):
    def test_the_roots_are_program_cs_functions(self):
        _, extraction = builder()
        self.assertEqual(program_functions(extraction.symbols), [MAIN, OTHER])

    def test_calls_in_source_order_with_unknowns_and_recursion(self):
        tree = builder()[0].tree(MAIN)
        self.assertEqual(outline(tree), ("Main", "expanded", [
            ("Run", "expanded", [
                ("Step", "expanded", [("Step", "recursive")]),
                ("Parts", "leaf"),
                ("part.Go", "unknown"),
                ("DotNetEnv.Env.NoClobber().TraversePath().Load", "unknown"),  # one row for the chain
            ]),
        ]))
        self.assertEqual(tree["low_level_calls"], 1)  # Console.WriteLine
        self.assertEqual((tree["owner"], tree["parameters"], tree["line"]), ("Program", ["string[] args"], 4))
        run = tree["children"][0]
        self.assertEqual(run["children"][2]["reason"], "can't tell the type of `part`")
        self.assertEqual(run["children"][3]["reason"], "DotNetEnv.Env is not in the parsed code")
        self.assertEqual(run["children"][3]["points_into"], ["DotNetEnv"])

    def test_a_function_is_expanded_once_per_response(self):
        b = builder()[0]
        b.tree(MAIN)
        self.assertEqual(outline(b.tree(OTHER)), ("Other", "expanded", [("Run", "seen")]))

    def test_the_depth_limit_leaves_more_to_ask_for(self):
        self.assertEqual(outline(builder(depth=1)[0].tree(MAIN)), ("Main", "expanded", [("Run", "more")]))


class TreeViewTest(SimpleTestCase):
    def post(self, **body):
        from api.cache import ANALYSES
        from api.tests import SHA, make_zipball
        ANALYSES.memory.clear()
        body = {"repo_url": "https://github.com/octo/demo", "commit": SHA, **body}
        with mock.patch("api.views.fetch_github_zipball", return_value=make_zipball(FILES)):
            return self.client.post("/api/tree", json.dumps(body), content_type="application/json")

    def test_program_cs_roots_then_any_function_as_root(self):
        data = self.post().json()
        self.assertEqual([r["id"] for r in data["roots"]], [MAIN, OTHER])
        self.assertEqual(data["counts"]["files"], 2)
        deeper = self.post(root="App.Service.Run(int)", depth=1).json()
        self.assertEqual(outline(deeper["roots"][0])[2][0], ("Step", "more"))

    def test_bad_requests(self):
        self.assertEqual(self.post(root="App.Service").status_code, 400)  # a class
        self.assertEqual(self.post(depth=0).status_code, 400)
        self.assertEqual(self.post(depth="2").status_code, 400)
