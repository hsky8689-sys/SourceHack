import unittest

from analysis.languages import MAX_FILE_BYTES, Verdict, classify, has_call_graph


def verdict(path: str, head: bytes = b"", size: int = 100, languages=None) -> Verdict:
    return classify(path, size, lambda: head, languages)


class ClassifyTest(unittest.TestCase):
    def test_sources_get_their_language(self):
        self.assertEqual(verdict("src/App/Program.cs"), Verdict("csharp", "source"))
        self.assertEqual(verdict("ai/gemini_client.py"), Verdict("python", "source"))
        self.assertEqual(verdict("web/index.tsx"), Verdict("tsx", "source"))
        self.assertEqual(verdict("src/LEGACY.CS"), Verdict("csharp", "source"))  # any case

    def test_project_files_belong_to_their_language(self):
        self.assertEqual(verdict("src/App/App.csproj"), Verdict("csharp", "manifest"))
        self.assertEqual(verdict("Directory.Packages.props"), Verdict("csharp", "manifest"))
        self.assertEqual(verdict("ai/requirements.txt"), Verdict("python", "manifest"))

    def test_a_file_without_an_extension_is_named_by_its_shebang(self):
        self.assertEqual(verdict("scripts/run", b"#!/usr/bin/env python3\nprint(1)\n"), Verdict("python", "source"))
        self.assertEqual(verdict("LICENSE", b"MIT License").skip, "not a known language")

    def test_languages_without_a_call_graph_are_skipped(self):
        self.assertEqual(verdict("README.md").skip, "markdown (no call graph)")
        self.assertEqual(verdict("Pages/Index.cshtml").skip, "razor (no call graph)")
        self.assertEqual(verdict("bin/Debug/App.dll").skip, "not a known language")

    def test_build_folders_are_skipped_only_for_their_own_toolchain(self):
        self.assertEqual(verdict("src/App/obj/Debug/App.GlobalUsings.g.cs").skip, "csharp build output")
        self.assertEqual(verdict("src/App/obj/App.csproj.nuget.g.props").skip, "csharp build output")
        self.assertEqual(verdict("bin/deploy.py"), Verdict("python", "source"))  # bin/ holds scripts in Python
        self.assertEqual(verdict("web/node_modules/left-pad/index.js").skip, "dependencies or build output")

    def test_generated_sources_are_skipped(self):
        self.assertEqual(verdict("Forms/Main.Designer.cs").skip, "csharp generated code")
        self.assertEqual(verdict("Migrations/20240101120000_Init.cs").skip, "csharp generated code")
        self.assertEqual(verdict("Migrations/README.cs"), Verdict("csharp", "source"))  # not a migration
        self.assertEqual(verdict("proto/doc_pb2.py").skip, "python generated code")
        self.assertEqual(verdict("wwwroot/js/chart.min.js").skip, "javascript generated code")

    def test_only_the_requested_languages(self):
        self.assertEqual(verdict("a/A.cs", languages={"csharp"}), Verdict("csharp", "source"))
        self.assertEqual(verdict("a/site.js", languages={"csharp"}).skip, "javascript (not requested)")
        self.assertEqual(verdict("requirements.txt", languages={"csharp"}).skip, "python (not requested)")

    def test_too_large(self):
        self.assertEqual(verdict("Big.cs", size=MAX_FILE_BYTES + 1).skip, "too large")


class CallGraphTest(unittest.TestCase):
    def test_deep_adapter_or_a_tags_query_that_marks_calls(self):
        self.assertTrue(has_call_graph("csharp"))
        self.assertTrue(has_call_graph("python"))
        self.assertFalse(has_call_graph("markdown"))
        self.assertFalse(has_call_graph("json"))  # no tags query at all
