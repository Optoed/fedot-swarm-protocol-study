"""Tests use only the three original records. No model or Docker needed."""

import io
import unittest
from contextlib import redirect_stdout

from verify_initial import HERE, audit, read, scores


class InitialResults(unittest.TestCase):
    def setUp(self):
        self.bundle = read(HERE / "initial.json")
        self.single = self.bundle["records"]["single"]

    def replay(self):
        with redirect_stdout(io.StringIO()):
            return audit(self.bundle)

    def test_three_original_records(self):
        result = self.replay()
        expected = {
            "single": (0.4891, 223676, 0.232693),
            "pipeline": (0.4861, 561221, 0.738082),
            "auto-swarm": (0.8314, 1666906, 2.149236),
        }
        for mode, (sas, tokens, cost) in expected.items():
            self.assertEqual(result[mode]["SAS"], sas)
            self.assertEqual(result[mode]["tokens"], tokens)
            self.assertAlmostEqual(result[mode]["usd"], cost, places=6)

    def test_no_mixing(self):
        self.bundle["other_series"] = []
        with self.assertRaises(ValueError):
            self.replay()

    def test_missing_mode(self):
        del self.bundle["records"]["pipeline"]
        with self.assertRaises(ValueError):
            self.replay()

    def test_changed_judge(self):
        self.bundle["judge"] = "different"
        with self.assertRaises(ValueError):
            self.replay()

    def test_missing_criterion(self):
        self.single["claims"]["D2"].pop()
        with self.assertRaises(ValueError):
            scores(self.single)

    def test_invalid_grade(self):
        self.single["claims"]["D1"][0][1] = 0.99
        with self.assertRaises(ValueError):
            scores(self.single)

    def test_inconsistent_sas(self):
        self.single["reported_sas"] += 0.01
        with self.assertRaises(ValueError):
            scores(self.single)

    def test_incomplete_cost(self):
        self.single["workers"][0][2] = None
        with self.assertRaises(ValueError):
            self.replay()


if __name__ == "__main__":
    unittest.main()
