"""The generic tier against one program written six times (fixtures/rosetta/<language>/).

Each version is the same small order pipeline, with the same planted cases:
- a recursive call (retry), a call into the other file (validate, announce), constructors (Pricer, Order);
- self.discount() inside Pricer, and save() declared by both Order and User;
- report handed to announce as a callback: the edge goes from where it is handed over (CLAUDE.md);
- library calls (print, JSON, exceptions), which must stay unresolved.

TRUTH is what the program does when it runs, written by hand. The tests pin what we find against it:
every truth edge found except the KNOWN_MISSING ones, and nothing else except the KNOWN_EXTRA ones.
"""
import threading
import unittest
from pathlib import Path

from analysis import generic
from analysis.generic import extract, resolve
from analysis.languages import classify

FIXTURES = Path(__file__).parent / "fixtures" / "rosetta"

TRUTH = {
    "python": {
        ("<module>", "main"), ("main", "process"), ("main", "Order.__init__"), ("process", "validate"),
        ("process", "Pricer.__init__"), ("process", "Pricer.total"), ("process", "Order.save"),
        ("process", "announce"), ("process", "report"), ("process", "retry"), ("retry", "retry"),
        ("Pricer.total", "Pricer.discount"),
    },
    "javascript": {
        ("<module>", "main"), ("main", "process"), ("main", "Order.constructor"), ("process", "validate"),
        ("process", "Pricer.constructor"), ("process", "Pricer.total"), ("process", "Order.save"),
        ("process", "announce"), ("process", "report"), ("process", "retry"), ("retry", "retry"),
        ("Pricer.total", "Pricer.discount"),
    },
    "java": {  # the JVM calls main: no top-level code
        ("App.main", "App.process"), ("App.main", "Order.Order"), ("App.process", "Lib.validate"),
        ("App.process", "Pricer.Pricer"), ("App.process", "Pricer.total"), ("App.process", "Order.save"),
        ("App.process", "Lib.announce"), ("App.process", "App.report"), ("App.process", "App.retry"),
        ("App.retry", "App.retry"), ("Pricer.total", "Pricer.discount"),
    },
    "go": {  # constructors are plain functions by convention: NewPricer, NewOrder
        ("main", "process"), ("main", "NewOrder"), ("process", "validate"), ("process", "NewPricer"),
        ("process", "Pricer.Total"), ("process", "Order.Save"), ("process", "announce"), ("process", "report"),
        ("process", "retry"), ("retry", "retry"), ("Pricer.Total", "Pricer.Discount"),
    },
    "php": {
        ("<module>", "main"), ("main", "process"), ("main", "Order.__construct"), ("process", "validate"),
        ("process", "Pricer.__construct"), ("process", "Pricer.total"), ("process", "Order.save"),
        ("process", "announce"), ("process", "report"), ("process", "retry"), ("retry", "retry"),
        ("Pricer.total", "Pricer.discount"),
    },
}
TRUTH["typescript"] = TRUTH["javascript"]

# order.save() with no declared type: both classes that declare save() are candidates (labelled heuristic).
KNOWN_EXTRA = {"python": {("process", "User.save")}, "javascript": {("process", "User.save")}}
# PHP passes the callback as a string, announce('report'): strings are not read as function names.
KNOWN_MISSING = {"php": {("process", "report")}}

# Calls that leave the parsed code: each must come out unresolved, never matched to project code.
LIBRARY_CALLS = {
    "python": {"print", "json.dumps", "ValueError", "callback"},
    "javascript": {"console.log", "JSON.stringify", "new Error", "callback"},
    "typescript": {"console.log", "JSON.stringify", "new Error", "callback"},
    "java": {"System.out.println", "String.valueOf", "new IllegalArgumentException", "callback.accept"},
    "go": {"fmt.Println", "json.Marshal", "string", "errors.New", "callback"},
    "php": {"json_encode", "new InvalidArgumentException"},
}


def analyze(language: str):
    folder = FIXTURES / language
    files = {f"{language}/{p.name}": p.read_bytes() for p in folder.iterdir()}
    languages = {path: classify(path, len(data), lambda: b"").language for path, data in files.items()}
    extraction = extract(files, languages)
    return extraction, resolve(extraction)


def short(symbol_id: str) -> str:
    return symbol_id.split(":", 1)[1]


class RosettaTest(unittest.TestCase):
    def test_every_language_parses_without_errors(self):
        for language in TRUTH:
            with self.subTest(language):
                extraction, _ = analyze(language)
                self.assertEqual(extraction.files_with_errors, [])

    def test_edges_match_what_the_program_does(self):
        for language, truth in TRUTH.items():
            with self.subTest(language):
                _, resolution = analyze(language)
                found = {(short(e.caller_id), short(e.callee_id)) for e in resolution.edges if e.callee_id}
                expected = (truth - KNOWN_MISSING.get(language, set())) | KNOWN_EXTRA.get(language, set())
                self.assertEqual(found, expected)

    def test_library_calls_stay_unresolved(self):
        for language, calls in LIBRARY_CALLS.items():
            with self.subTest(language):
                extraction, resolution = analyze(language)
                sites = {c.id: c for c in extraction.call_sites}
                unresolved = {sites[e.call_site_id].callee_text for e in resolution.edges if e.callee_id is None}
                self.assertEqual(unresolved, calls)

    def test_a_declared_type_settles_which_save(self):
        # order: Order (TypeScript, Java, Go, PHP) fixes the target; untyped Python and JS can only guess.
        for language, label in [("typescript", "resolved"), ("java", "resolved"), ("go", "resolved"),
                                ("php", "resolved"), ("python", "heuristic"), ("javascript", "heuristic")]:
            with self.subTest(language):
                _, resolution = analyze(language)
                saves = [e for e in resolution.edges if e.callee_id and short(e.callee_id).endswith((".save", ".Save"))]
                self.assertTrue(saves)
                self.assertEqual({e.resolution for e in saves}, {label})

    def test_self_calls_and_same_file_calls_are_resolved(self):
        for language in TRUTH:
            with self.subTest(language):
                _, resolution = analyze(language)
                labels = {(short(e.caller_id), short(e.callee_id)): e.resolution for e in resolution.edges if e.callee_id}
                discount = next(v for k, v in labels.items() if k[0].endswith(("total", "Total")))
                self.assertEqual(discount, "resolved")
                retry = next(v for k, v in labels.items() if k[0].endswith("retry"))
                self.assertEqual(retry, "resolved")

    def test_a_callback_is_an_edge_from_where_it_is_handed_over(self):
        for language in TRUTH.keys() - KNOWN_MISSING.keys():
            with self.subTest(language):
                extraction, resolution = analyze(language)
                refs = {c.id for c in extraction.call_sites if c.kind == "ref"}
                handed = [e for e in resolution.edges if e.call_site_id in refs]
                self.assertEqual([(short(e.callee_id), e.resolution) for e in handed],
                                 [("App.report" if language == "java" else "report", "heuristic")])
                self.assertTrue(short(handed[0].caller_id).endswith("process"))

    def test_entry_points(self):
        for language in TRUTH:
            with self.subTest(language):
                _, resolution = analyze(language)
                kinds = sorted(resolution.entry_points.values())
                self.assertEqual(kinds, ["main"] if language in ("java", "go") else ["main", "top-level"])


if __name__ == "__main__":
    unittest.main()


class ThreadTest(unittest.TestCase):
    def test_a_request_thread_can_load_a_language(self):
        """runserver answers each request on its own thread, and the pack's native object refuses use from any
        thread but the one that made it: a PanicException, which Django cannot catch (it is not an Exception)."""
        generic._pack()  # made here first, as the first request would
        outcome = []

        def load():
            try:
                generic._pack().language("python")
                outcome.append("ok")
            except BaseException as e:
                outcome.append(type(e).__name__)

        thread = threading.Thread(target=load)
        thread.start()
        thread.join()
        self.assertEqual(outcome, ["ok"])
