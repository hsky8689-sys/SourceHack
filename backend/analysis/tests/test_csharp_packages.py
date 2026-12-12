import unittest
from types import SimpleNamespace

from analysis.csharp import extract, resolve
from analysis.csharp.packages import expand_packages, find_source, list_packages
from sourcehack2026.models import Extraction

CSPROJ = b"""<Project Sdk="Microsoft.NET.Sdk.Web">
  <ItemGroup>
    <PackageReference Include="UAParser" Version="3.1.47" />
    <PackageReference Include="DotNetEnv">
      <Version>3.0.0</Version>
    </PackageReference>
    <PackageReference Include="Newtonsoft.Json" Version="13.0.3" />
    <PackageReference Include="Microsoft.EntityFrameworkCore" Version="8.0.0" />
    <PackageReference Include="Serilog" Version="[3.0,4.0)" />
    <PackageReference Include="StackExchange.Redis" />
  </ItemGroup>
</Project>"""

SERVICE = b"""using UAParser;
using Serilog;
using StackExchange.Redis;

namespace App;

public class Svc
{
    public string Describe(string ua)
    {
        DotNetEnv.Env.Load();
        Log.Information("describing");
        var parser = Parser.GetDefault();
        return parser.Parse(ua).ToString();
    }
}
"""

PROJECT = {
    "App/App.csproj": CSPROJ,
    "Directory.Packages.props": b'<Project><ItemGroup><PackageVersion Include="StackExchange.Redis" '
                                b'Version="2.7.4" /></ItemGroup></Project>',
    "App/Svc.cs": SERVICE,
    "Tests/Tests.csproj": b'<Project><ItemGroup><PackageReference Include="xunit" Version="2.6.0" />'
                          b'</ItemGroup></Project>',
    "Tests/T.cs": b"using Xunit; public class T { public void A() { Assert.True(true); } }",
}

LIBRARY = {
    "UAParser/UAParser.cs": b"""namespace UAParser
{
    public class Parser
    {
        public static Parser GetDefault() => CreateDefaultParser();
        private static Parser CreateDefaultParser() => new Parser(new MinimalYamlParser("rules"));
        private Parser(MinimalYamlParser yaml) { }
        public ClientInfo Parse(string ua) => new ClientInfo();
    }
    internal class MinimalYamlParser { public MinimalYamlParser(string yaml) { } }
    public class ClientInfo { }
}""",
    "UAParser.Tests/ParserTests.cs": b"namespace UAParser.Tests { public class ParserTests { } }",
    "UAParser/UAParser.csproj": b"<Project />",
}

NUSPECS = {
    ("uaparser", "3.1.47"): '<package><metadata><repository url="https://github.com/ua-parser/uap-csharp" />'
                            '</metadata></package>',
    ("dotnetenv", "3.0.0"): "<package><metadata><projectUrl>https://gitlab.com/x/y</projectUrl></metadata></package>",
}


class FakeSources:
    """nuget.org and GitHub as dictionaries; `calls` counts what reached the network."""

    def __init__(self, tags=(), commit_in_nuspec=None, files=LIBRARY, skipped=None):
        self.calls: list[str] = []
        self._tags, self._commit, self._files, self._skipped = list(tags), commit_in_nuspec, files, skipped or {}
        self.asked_until: str | None = None

    def nuspec(self, package, version):
        self.calls.append(f"nuspec {package}")
        text = NUSPECS.get((package.lower(), version))
        if text and self._commit:
            text = text.replace("/>", f'commit="{self._commit}" />', 1)
        return text

    def published(self, package, version):
        return "2021-05-26T19:42:33.167+00:00"

    def tags(self, owner, repo):
        return self._tags

    def commit_before(self, owner, repo, when):
        self.asked_until = when
        return "809de48566c8"

    def repo_files(self, owner, repo, ref, max_total_bytes):
        self.calls.append(f"download {owner}/{repo}@{ref}")
        return SimpleNamespace(files=self._files, skipped=self._skipped)


class DictCache(dict):
    """A PackageCache that never forgets; the real one is api/cache.py."""
    def set(self, key, value):
        self[key] = value


class ExpandTest(unittest.TestCase):
    def setUp(self):
        self.cache = DictCache()
        self.project = extract(PROJECT)
        self.resolution = resolve(self.project)

    def expand(self, sources):
        return expand_packages(PROJECT, self.project, self.resolution, sources, self.cache)

    def test_list_packages(self):
        self.assertEqual([(p.name, p.version, p.project) for p in list_packages(PROJECT)], [
            ("UAParser", "3.1.47", "App/App.csproj"),
            ("DotNetEnv", "3.0.0", "App/App.csproj"),               # <Version> as a child element
            ("Newtonsoft.Json", "13.0.3", "App/App.csproj"),
            ("Microsoft.EntityFrameworkCore", "8.0.0", "App/App.csproj"),
            ("Serilog", "[3.0,4.0)", "App/App.csproj"),
            ("StackExchange.Redis", "2.7.4", "App/App.csproj"),     # version from Directory.Packages.props
            ("xunit", "2.6.0", "Tests/Tests.csproj"),
        ])

    def test_what_happens_to_each_package(self):
        _, report = self.expand(FakeSources())
        self.assertEqual([(e.package, e.status, e.reason) for e in report], [
            ("UAParser", "expanded", "1 source file; guess: the last commit before the 2021-05-26 release"),
            ("StackExchange.Redis", "failed", "not found on nuget.org"),
            ("DotNetEnv", "failed", "source is not on GitHub (https://gitlab.com/x/y)"),  # matched by DotNetEnv.Env.Load()
            # skipped ones keep the ranking: most unresolved calls pointing into them first
            ("Serilog", "skipped", "version '[3.0,4.0)' is not an exact version"),
            ("xunit", "skipped", "framework or test tooling: never expanded"),  # Assert.True is unresolved
            ("Newtonsoft.Json", "skipped", "no unresolved call points into it"),
            ("Microsoft.EntityFrameworkCore", "skipped", "framework or test tooling: never expanded"),
        ])
        uaparser = report[0]
        self.assertEqual((uaparser.repository, uaparser.commit, uaparser.commit_source),
                         ("ua-parser/uap-csharp", "809de48566c8", "release-date"))

    def test_the_limit_is_a_parameter(self):
        def statuses(limit):
            sources = FakeSources()
            _, report = expand_packages(PROJECT, self.project, self.resolution, sources, max_packages=limit)
            return [(e.status, e.reason) for e in report if e.package in ("UAParser", "StackExchange.Redis", "DotNetEnv")], sources

        off, sources = statuses(0)
        self.assertEqual(off, [("skipped", "over the limit of 0 packages")] * 3)
        self.assertEqual(sources.calls, [])  # nothing downloaded
        one, _ = statuses(1)
        self.assertEqual(len([s for s in one if s[0] != "skipped"]), 1)
        self.assertEqual(one.count(("skipped", "over the limit of 1 package")), 2)

    def test_project_calls_follow_into_the_library(self):
        libraries, _ = self.expand(FakeSources())
        merged = Extraction.merged(self.project, *libraries)
        resolution = resolve(merged)
        describe = "App.Svc.Describe(string)"

        def targets(caller, callee_text):
            site = next(c for c in merged.call_sites if c.caller_id == caller and c.callee_text == callee_text)
            return [(e.callee_id, e.resolution) for e in resolution.edges if e.call_site_id == site.id]

        self.assertEqual(targets(describe, "Parser.GetDefault"), [("UAParser.Parser.GetDefault()", "resolved")])
        # var parser = Parser.GetDefault(): typed from GetDefault's return type
        self.assertEqual(targets(describe, "parser.Parse"), [("UAParser.Parser.Parse(string)", "resolved")])
        # and on into the library, which is the demo's chain
        self.assertEqual(targets("UAParser.Parser.GetDefault()", "CreateDefaultParser"),
                         [("UAParser.Parser.CreateDefaultParser()", "resolved")])
        self.assertEqual(targets("UAParser.Parser.CreateDefaultParser()", "new Parser"),
                         [("UAParser.Parser..ctor(MinimalYamlParser)", "resolved")])
        library_symbols = [s for s in merged.symbols if s.origin == "library"]
        self.assertEqual({s.package for s in library_symbols}, {"UAParser@3.1.47"})
        self.assertNotIn("UAParser.Tests.ParserTests", {s.id for s in library_symbols})  # library tests dropped

    def test_commit_from_the_nuspec_then_a_tag_then_the_release_date(self):
        self.assertEqual(find_source("UAParser", "3.1.47", FakeSources(commit_in_nuspec="abc123"))[2:4],
                         ("abc123", "nuspec"))
        self.assertEqual(find_source("UAParser", "3.1.47", FakeSources(tags=["v3.1.46", "v3.1.47"]))[2:4],
                         ("v3.1.47", "tag"))
        self.assertEqual(find_source("UAParser", "3.1.47", FakeSources(tags=["v13.1.47", "2.3.1.47"]))[2:4],
                         ("809de48566c8", "release-date"))  # neither tag is 3.1.47
        sources = FakeSources()
        find_source("UAParser", "3.1.47", sources)
        self.assertEqual(sources.asked_until, "2021-05-26T19:42:33Z")

    def test_expanded_packages_are_cached(self):
        first = FakeSources()
        self.expand(first)
        second = FakeSources()
        _, report = self.expand(second)
        self.assertIn("download ua-parser/uap-csharp@809de48566c8", first.calls)
        self.assertNotIn("nuspec UAParser", second.calls)  # a version never changes
        self.assertIn("nuspec StackExchange.Redis", second.calls)  # failures are retried
        self.assertEqual(report[0].status, "expanded")
        self.assertEqual(list(self.cache), ["uaparser@3.1.47"])

    def test_too_large_library(self):
        _, report = self.expand(FakeSources(skipped={"over the total size limit": 3}))
        self.assertEqual((report[0].package, report[0].status, report[0].reason),
                         ("UAParser", "failed", "source over 5 MB: too large to expand"))


if __name__ == "__main__":
    unittest.main()
