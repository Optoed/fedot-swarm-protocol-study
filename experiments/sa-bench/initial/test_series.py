"""Tests use temporary fixtures. No credentials or requests and no saved experimental data."""
import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import results
from results import (CHAIN, GENERATOR, HERE, JUDGE, RUNS, TASK, digest, read, receipt,
                     summarize, workspace)
from verify_initial import SIZES


def write(path, obj):
    path.write_text(json.dumps(obj), encoding="utf8")


class TestSeries(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.out = Path(self.temp.name)
        write(self.out / "series.json", dict(live=True, task=TASK, judge=JUDGE,
              generator=GENERATOR, sources=digest(HERE / "sources.json"),
              image=read(HERE / "plan.json")["docker_image"]))
        for n, mode in RUNS:
            w = workspace(self.out, n, mode)
            (w / "repo").mkdir(parents=True)
            (w / "repo/code.py").write_text("# unit-test fixture")
            (w / "TASK.md").write_text("test")
            roles = {"single": ["sole reproducer"], "pipeline": CHAIN,
                     "auto-swarm": ["swarm architect", "x", "y", "integration repair lead"]}[mode]
            if mode == "auto-swarm":
                write(w / "ROLES.json", dict(roles=[dict(name=r, mission="test") for r in ("x","y")]))
            workers = [dict(role=r, cost_usd=n, usage=dict(total_tokens=100), text="ok",
                            session_id=f"{n}-{mode}-{i}", stop_reason="end_turn")
                       for i, r in enumerate(roles)]
            write(w.with_suffix(".json"), dict(mode=mode, task_id=TASK, outcome="ok", workers=workers))
            level = n / 4
            dims = {d: dict(score=level, claims=[dict(id=f"{TASK}-{d}-{i:03}", score=level)
                            for i in range(1, count + 1)]) for d, count in SIZES.items()}
            write(w.with_suffix(".sau-score.json"), dict(model=JUDGE, paper_id=TASK, dimensions=dims,
                  overall_score=level, repo_path=str(w / "repo")))
            write(w.with_suffix(".verified.json"), receipt(w))
        self.last = w
        self.patch = patch.object(results, "PINS", dict(task=digest(w / "TASK.md"), paper={}))
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_nine_trials(self):
        with redirect_stdout(io.StringIO()):
            summarize(self.out)
        with (self.out / "summary.csv").open() as f:
            rows = list(csv.DictReader(f))
        sas = [r for r in rows if r["metric"] == "SAS"]
        self.assertEqual(len(sas), 3)
        for row in sas:
            self.assertEqual(float(row["mean"]), .5)
            self.assertEqual(float(row["sample_sd"]), .25)
            self.assertEqual(float(row["minimum"]), .25)
            self.assertEqual(float(row["maximum"]), .75)
        with (self.out / "trials.csv").open() as f:
            self.assertEqual(len(list(csv.DictReader(f))), 9)

    def test_changed_judge(self):
        p = self.last.with_suffix(".sau-score.json")
        write(p, dict(read(p), model="different"))
        write(self.last.with_suffix(".verified.json"), receipt(self.last))
        with self.assertRaisesRegex(ValueError, "judge"):
            summarize(self.out)

    def test_duplicate_session(self):
        p = self.last.with_suffix(".json")
        obj = read(p)
        obj["workers"][1]["session_id"] = obj["workers"][0]["session_id"]
        write(p, obj)
        write(self.last.with_suffix(".verified.json"), receipt(self.last))
        with self.assertRaisesRegex(ValueError, "reused"):
            summarize(self.out)

    def test_dry(self):
        write(self.out / "series.json", dict(live=False))
        with self.assertRaisesRegex(ValueError, "dry"):
            summarize(self.out)

    def test_incomplete(self):
        self.last.with_suffix(".verified.json").unlink()
        with self.assertRaises(FileNotFoundError):
            summarize(self.out)
        self.assertFalse((self.out / "summary.csv").exists())

    def test_modified_solution(self):
        (self.last / "repo/code.py").write_text("# changed")
        with self.assertRaisesRegex(ValueError, "modified"):
            summarize(self.out)


if __name__ == "__main__":
    unittest.main()
