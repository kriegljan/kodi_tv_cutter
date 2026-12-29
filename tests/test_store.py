import os
import tempfile
import unittest

import helpers  # noqa: F401
from tvcutter.cutlist import Cut, CutList
from tvcutter.store import CutListStore, cut_output_path, edl_path


class Store(unittest.TestCase):
    def test_roundtrip_and_isolation(self):
        with tempfile.TemporaryDirectory() as d:
            store = CutListStore(os.path.join(d, "cutlists"))
            a, b = "/rec/Dame, König, As, Spion.ts", "/rec/other.ts"
            self.assertEqual(store.load(a).cuts, [])
            store.save(a, CutList([Cut(0, 35.5)]))
            self.assertEqual(store.load(a).cuts, [Cut(0, 35.5)])
            self.assertEqual(store.load(b).cuts, [])
            store.delete(a)
            self.assertEqual(store.load(a).cuts, [])

    def test_paths(self):
        self.assertEqual(edl_path("/r/Ice Age!.ts"), "/r/Ice Age!.edl")
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "film.ts")
            first = cut_output_path(src)
            self.assertEqual(first, os.path.join(d, "film (cut).ts"))
            open(first, "w").close()
            self.assertEqual(cut_output_path(src), os.path.join(d, "film (cut) 2.ts"))


if __name__ == "__main__":
    unittest.main()
