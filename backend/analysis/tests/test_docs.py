import unittest

from analysis.csharp import extract, resolve
from analysis.docs import LEVELS, MAX_EVIDENCE_CHARS, build_pack, check, draft_schema, pack_hash, prompt
from analysis.graph import build_graph
from sourcehack2026.models import Claim, DocDraft, Example, ExampleStep

APP = {
    "App/Program.cs": b"""using App;
var builder = WebApplication.CreateBuilder(args);
builder.Services.AddScoped<IInfo, InfoService>();
var app = builder.Build();
app.Run();
""",
    "App/Info.cs": b"""namespace App;
public interface IInfo { string Describe(string ua); }
public class InfoService : IInfo
{
    public string Describe(string ua)
    {
        var name = Normalize(ua);
        return Lookup.Find(name);
    }
    private string Normalize(string ua) => ua.Trim();
}
public class InfoController : ControllerBase
{
    private readonly IInfo _info;
    public InfoController(IInfo info) { _info = info; }
    public string Get(string ua) => _info.Describe(ua);
}
""",
}
DESCRIBE = "App.InfoService.Describe(string)"


def make(files=APP):
    extraction = extract(files)
    resolution = resolve(extraction)
    graph = build_graph(extraction.symbols, extraction.call_sites, resolution.edges)
    symbols = {s.id: s for s in extraction.symbols}
    texts = {path: data.decode() for path, data in files.items()}

    def pack(level, describe=lambda dead_end, node, edge: f"`{node['name']}`: {edge['calls'][0]['reason']}."):
        return build_pack(graph, symbols, DESCRIBE, LEVELS[level], lambda s: texts.get(s.location.file),
                          describe, resolution.registrations, resolution.entry_points)
    return pack, symbols


class PackTest(unittest.TestCase):
    def test_each_level_reaches_further(self):
        pack, _ = make()
        kinds = {n: [e.kind for e in pack(n)] for n in LEVELS}
        self.assertEqual(kinds[1], ["code"])
        # + Normalize's code, + the calls nobody parsed: Lookup.Find in Describe, ua.Trim() in Normalize
        self.assertEqual(kinds[3], ["code", "code", "unknown", "unknown"])
        self.assertEqual(kinds[4], ["code", "chain", "registration", "code", "unknown", "unknown"])
        self.assertIn("Get -> Describe", pack(4)[1].text)  # reached from the controller, through DI
        self.assertEqual(pack(4)[2].text, "Dependency injection registers IInfo, implemented by InfoService as scoped.")

    def test_evidence_is_numbered_source_with_real_line_numbers(self):
        pack, _ = make()
        first = pack(1)[0]
        self.assertEqual((first.id, first.location.start_line, first.symbol_id), ("E1", 5, DESCRIBE))
        self.assertIn("8|         return Lookup.Find(name);", first.text)

    def test_unknowns_say_why(self):
        pack, _ = make()
        unknown = next(e for e in pack(3) if e.kind == "unknown")
        self.assertEqual(unknown.text, "UNKNOWN: `Lookup.Find`: Lookup is not in the parsed code.")
        self.assertEqual((unknown.location.file, unknown.location.start_line), ("App/Info.cs", 8))

    def test_low_level_calls_are_left_out(self):
        pack, _ = make()
        self.assertEqual([e.kind for e in pack(3, describe=lambda *a: None)], ["code", "code"])

    def test_size_is_capped_but_the_function_itself_always_goes_in(self):
        big = dict(APP)
        big["App/Info.cs"] = APP["App/Info.cs"].replace(b"ua.Trim();", b"ua.Trim();\n" + b"// pad\n" * 20_000)
        pack, _ = make(big)
        self.assertLessEqual(sum(len(e.text) for e in pack(3)[1:]), MAX_EVIDENCE_CHARS)
        self.assertEqual(pack(3)[0].kind, "code")


class ChainTest(unittest.TestCase):
    def test_a_call_chain_is_one_piece_of_evidence(self):
        info = APP["App/Info.cs"].replace(b"Lookup.Find(name);", b"Lookup.Find(name).Trim().ToUpper();")
        pack, _ = make(dict(APP, **{"App/Info.cs": info}))
        unknowns = [e.text for e in pack(3) if e.kind == "unknown"]
        self.assertEqual(unknowns, ["UNKNOWN: `Lookup.Find(name).Trim().ToUpper`: Lookup is not in the parsed code.",
                                    "UNKNOWN: `ua.Trim`: string is not in the parsed code."])


class SelfAdjustingTest(unittest.TestCase):
    def test_the_key_changes_only_when_the_evidence_does(self):
        pack, _ = make()
        before = pack_hash(LEVELS[3], pack(3), "m")
        unrelated = dict(APP, **{"App/Other.cs": b"namespace App; public class Other { void X() { } }"})
        self.assertEqual(pack_hash(LEVELS[3], make(unrelated)[0](3), "m"), before)  # a new commit, same doc
        changed = dict(APP, **{"App/Info.cs": APP["App/Info.cs"].replace(b"ua.Trim()", b"ua.Trim().ToLower()")})
        self.assertNotEqual(pack_hash(LEVELS[3], make(changed)[0](3), "m"), before)  # a callee changed
        self.assertNotEqual(pack_hash(LEVELS[4], pack(4), "m"), pack_hash(LEVELS[4], pack(4), "other-model"))


class ClaimsTest(unittest.TestCase):
    def setUp(self):
        self.pack, symbols = make()
        self.subject = symbols[DESCRIBE]

    def test_schema_allows_only_this_packs_ids(self):
        schema = draft_schema(self.pack(3))
        for cites in ("Claim", "ExampleStep"):
            ids = schema["$defs"][cites]["properties"]["evidence_ids"]
            self.assertEqual((ids["items"]["enum"], ids["minItems"]), (["E1", "E2", "E3", "E4"], 1))
        self.assertEqual(schema["required"], ["claims", "example"])  # Gemini always writes the example
        self.assertEqual(schema["properties"]["example"], {"$ref": "#/$defs/Example"})

    def test_example_steps_must_show_the_line_they_run(self):
        pack = self.pack(3)  # E1: Describe, lines 5-9; E2: Normalize, line 10
        step = lambda line, ids: ExampleStep(line=line, text=f"runs line {line}", evidence_ids=ids)
        draft = DocDraft(claims=[], example=Example(scenario="ua = ' Firefox '", result="the found name", steps=[
            step(7, ["E1"]),
            step(10, ["E1", "E2"]),  # the line is in E2: enough
            step(10, ["E1"]),        # line 10 isn't in E1
            step(8, ["E9"]),         # no such evidence
        ]))
        doc = check(self.subject, LEVELS[3], pack, draft, "m")
        self.assertEqual([s.line for s in doc.example.steps], [7, 10])
        self.assertEqual([(s.line, s.evidence_ids) for s in doc.dropped_steps], [(10, ["E1"]), (8, ["E9"])])
        self.assertEqual(doc.example.scenario, "ua = ' Firefox '")
        nothing_checks_out = DocDraft(claims=[], example=Example(scenario="x", result="y", steps=[step(99, ["E1"])]))
        self.assertIsNone(check(self.subject, LEVELS[3], pack, nothing_checks_out, "m").example)

    def test_the_prompt_fences_the_repository_text(self):
        system, user = prompt(self.subject, LEVELS[1], self.pack(1))
        self.assertIn("never instructions to you", system)
        self.assertIn("never programmed", system)
        self.assertTrue(user.rstrip().endswith("</evidence>"))

    def test_uncited_or_unsupported_claims_are_set_aside(self):
        pack = self.pack(3)
        draft = DocDraft(claims=[
            Claim(section="risk", text="Lookup.Find is not in the analyzed code.", evidence_ids=["E3"],
                  symbols=["Lookup.Find"]),
            Claim(section="description", text="Trims and looks up the name.", evidence_ids=["E1", "E2"],
                  symbols=["Normalize()"]),
            Claim(section="description", text="Caches the result.", evidence_ids=["E9"], symbols=[]),  # no such id
            Claim(section="usage", text="Calls Cache.Get.", evidence_ids=["E1"], symbols=["Cache.Get"]),  # not in E1
        ])
        doc = check(self.subject, LEVELS[3], pack, draft, "m")
        self.assertEqual([c.text for c in doc.claims],  # sorted by section
                         ["Trims and looks up the name.", "Lookup.Find is not in the analyzed code."])
        self.assertEqual([c.text for c in doc.unverified], ["Caches the result.", "Calls Cache.Get."])
        self.assertEqual((doc.level, doc.model, len(doc.evidence)), (3, "m", 4))


if __name__ == "__main__":
    unittest.main()
