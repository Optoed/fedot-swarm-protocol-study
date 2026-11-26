"""Freeze an external comparison on fresh tasks from the local MATH snapshots."""
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "swarm-dev"))
from benchmarks.workflow_search.prepare import choose
from benchmarks.workflow_search.confirmed import validate_plan

def load(p):
    return json.loads(p.read_text(encoding="utf8"))

def questions(x):
    if isinstance(x, list):
        for item in x:
            yield from questions(item)
    if isinstance(x, dict):
        if isinstance(x.get("question"), str):
            yield x["question"].strip()
        for item in x.values():
            yield from questions(item)

def build():
    runs = ROOT / "workflow-runs"
    old = load(runs / "main-v5-confirmed-plan.json")
    last = runs / "main-v6-progressive-plan.json"
    used = set(questions(load(last)))
    for name, expected in load(last)["exclusion_source_hashes"].items():
        p = runs / name.replace("\\", "/")
        assert hashlib.sha256(p.read_bytes()).hexdigest() == expected
        used.update(questions(load(p)))
    plan = {k:old[k] for k in ("model","max_tokens","temperature","near_tie_margin","workflows","labels")}
    plan.update(replicates=2, seed=20261125, excluded_questions=len(used), search=[],confirmation=[],test=[])
    for d,(domain,folder) in enumerate([("algebra","math-algebra-data-v1"),("intermediate_algebra","math-intermediate-level5-v1")]):
        raw = runs / folder
        manifest = load(raw / "source-manifest.json")["pages"]
        for i,(part,split,n) in enumerate([("search","train",12),("confirmation","train",4),("test","test",24)]):
            rows = []
            for p in sorted(raw.glob(f"{split}-*.json")):
                assert hashlib.sha256(p.read_bytes()).hexdigest() == manifest[p.name]["sha256"]
                rows.extend(row for row in load(p)["rows"] if row["row"]["problem"].strip() not in used)
            selected = choose(rows,n,plan["seed"] + 10*d+i,5)
            plan[part].extend(t | {"id":f"math-{domain}-{split}-{t['row_index']}","domain":domain} for t in selected)
            used.update(t["question"].strip() for t in selected)
    validate_plan(plan)
    assert len(set(questions(plan))) == 80
    return plan

if __name__ == "__main__":
    target = HERE / "plan.json"
    data = json.dumps(build(), ensure_ascii=False,indent=2) + "\n"
    if target.exists() and target.read_text(encoding="utf8") != data:
        raise ValueError("Frozen plan differs")
    target.write_text(data,encoding="utf8")
