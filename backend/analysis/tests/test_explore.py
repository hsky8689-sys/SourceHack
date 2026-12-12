import unittest

import networkx as nx

from analysis.explore import PathError, walk

# E -> F; F calls B, then ?f:11 (a stop), then C. B calls ?b:5 (a stop), ?b:6 (low level), L (library).
# C calls ?c:3 (a stop) and F again (a cycle). L, in a library, calls ?l:1 (a stop the project never reaches).
D1, D2, D3, D4, D5 = "?f.cs:11:1", "?b.cs:5:1", "?b.cs:6:1", "?c.cs:3:1", "?l.cs:1:1"


def make_graph() -> nx.DiGraph:
    graph = nx.DiGraph()
    for node in "EFBC":
        graph.add_node(node, name=node, kind="method", origin="project", package=None)
    graph.add_node("L", name="L", kind="method", origin="library", package="Lib@1.0")
    for caller, callee, site, reason in [
        ("E", "F", "e.cs:1:1", None), ("F", "B", "f.cs:10:1", None), ("F", D1, "f.cs:11:1", "stop"),
        ("F", "C", "f.cs:12:1", None), ("B", D2, "b.cs:5:1", "stop"), ("B", D3, "b.cs:6:1", "low level"),
        ("B", "L", "b.cs:7:1", None), ("C", D4, "c.cs:3:1", "stop"), ("C", "F", "c.cs:4:1", None),
        ("L", D5, "l.cs:1:1", "stop"),
    ]:
        if callee.startswith("?"):
            graph.add_node(callee, name=callee, kind="unresolved", origin="unknown")
        resolution = "unresolved" if callee.startswith("?") else "resolved"
        graph.add_edge(caller, callee, resolution=resolution,
                       calls=[{"call_site_id": site, "resolution": resolution, "reason": reason}])
    return graph


def is_stop(node, data, edge):
    return edge["calls"][0]["reason"] == "stop"


class WalkTest(unittest.TestCase):
    def setUp(self):
        self.graph = make_graph()

    def walk(self, path, selected=None):
        found = walk(self.graph, path, is_stop, selected)
        return found.root, found.path, found.stop

    def test_all_resolved_starts_below_the_last_node(self):
        self.assertEqual(self.walk(["E", "F"]), ("F", ["E", "F", D1], D1))  # closest first: B has no stop itself

    def test_after_a_stop_goes_on_past_it(self):
        # F's direct calls are done (C has no direct stop), so one level deeper: B's ?b:5
        self.assertEqual(self.walk(["E", "F", D1]), ("F", ["E", "F", "B", D2], D2))

    def test_low_level_and_library_code_are_not_stops(self):
        root, path, stop = self.walk(["E", "F", "B", D2])
        self.assertEqual((root, stop), ("B", None))  # ?b:6 is low level; L is library code, not walked into
        self.assertEqual(path, ["E", "F", "B"])

    def test_selecting_an_earlier_node_searches_wider_without_repeats(self):
        self.assertEqual(self.walk(["E", "F", "B", D2], selected="F"), ("F", ["E", "F", "C", D4], D4))
        self.assertEqual(self.walk(["E", "F", "C", D4], selected="F")[2], None)  # then nothing is left

    def test_selecting_a_stop_is_the_same_as_ending_the_path_there(self):
        self.assertEqual(self.walk(["E", "F", D1], selected=D1), self.walk(["E", "F", D1]))

    def test_selecting_a_resolved_node_without_a_stop_below_starts_fresh(self):
        self.assertEqual(self.walk(["E", "F", "C"], selected="F"), ("F", ["E", "F", D1], D1))

    def test_a_path_of_one_stop(self):
        self.assertEqual(self.walk([D1]), ("F", ["F", "B", D2], D2))

    def test_started_inside_a_library_it_walks_that_library(self):
        self.assertEqual(self.walk(["L"]), ("L", ["L", D5], D5))

    def test_paths_that_dont_belong_to_the_graph(self):
        with self.assertRaisesRegex(PathError, "doesn't call"):
            self.walk(["E", "B"])
        with self.assertRaisesRegex(PathError, "not in this analysis"):
            self.walk(["E", "Nope"])
        with self.assertRaisesRegex(PathError, "not on the path"):
            self.walk(["E", "F"], selected="B")
        with self.assertRaisesRegex(PathError, "empty"):
            self.walk([])


if __name__ == "__main__":
    unittest.main()
