import unittest

from analysis.csharp.unknowns import Unknown, classify
from sourcehack2026.models import PackageExpansion


def package(name, status="skipped"):
    return PackageExpansion(package=name, version="1.0.0", status=status, reason="test")


PACKAGES = [package("UAParser"), package("StackExchange.Redis", "failed"), package("DotNetEnv"),
            package("Polly", "expanded"), package("Moq")]
USINGS = ["System", "UAParser", "StackExchange.Redis", "Polly", "Moq"]


class ClassifyTest(unittest.TestCase):
    def classify(self, reason, callee="x.Call", usings=USINGS, bases=None):
        return classify(reason, callee, usings, PACKAGES, bases)

    def test_dotnet_is_low_level(self):
        for reason in ["Guid is not in the parsed code",
                       "`request.Headers` goes through HttpContext, which is not in the parsed code",
                       "List<long> is not in the parsed code", "ArgumentNullException is not in the parsed code",
                       "System.Text.StringBuilder is not in the parsed code"]:
            self.assertIsNone(self.classify(reason), reason)

    def test_code_in_a_package_we_did_not_expand(self):
        self.assertEqual(self.classify("Parser is not in the parsed code", "Parser.GetDefault"),
                         Unknown("package", ["UAParser", "StackExchange.Redis"]))  # "may": by the file's usings
        self.assertIsNone(self.classify("Parser is not in the parsed code", usings=["System"]))
        self.assertIsNone(self.classify("Parser is not in the parsed code", usings=["Polly", "Moq"]))  # expanded, test tooling

    def test_a_qualified_call_names_its_package(self):
        self.assertEqual(self.classify("DotNetEnv.Env is not in the parsed code", "DotNetEnv.Env.Load"),
                         Unknown("package", ["DotNetEnv"]))

    def test_resolver_gaps_are_always_stops(self):
        self.assertEqual(self.classify("can't tell the type of `x`", usings=["System"]), Unknown("resolver", []))
        self.assertEqual(self.classify("`_store` is IStore; 4 implementations", usings=["System"]).kind, "resolver")

    def test_members_inherited_from_dotnet(self):
        reason = "BadRequest is not declared in ClientsController or its parsed bases"
        self.assertIsNone(self.classify(reason, bases={"ClientsController": ["ControllerBase"]}))
        self.assertEqual(self.classify(reason).kind, "package")  # bases unknown: the usings decide


if __name__ == "__main__":
    unittest.main()
