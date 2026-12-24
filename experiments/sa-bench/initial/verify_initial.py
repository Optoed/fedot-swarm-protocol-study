"""Replay only saved initial grades and costs. No evaluator, network or generation."""

import argparse
import json
from hashlib import sha256
from math import isclose, isfinite
from pathlib import Path
from statistics import mean

HERE = Path(__file__).resolve().parent
TASK = "avg-reward-pg"
SIZES = {"D1": 9, "D2": 7, "D3": 3, "D4": 3}
MODES = ("single", "pipeline", "auto-swarm")


def check(test, message):
    if not test:
        raise ValueError(message)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def parse_score(score):
    check(score["paper_id"] == TASK, "wrong paper")
    return {
        "claims": {
            d: [[c["id"], c["score"]] for c in group["claims"]]
            for d, group in score["dimensions"].items()
        },
        "reported_sas": score["overall_score"],
    }


def scores(record):
    groups = record["claims"]
    check(set(groups) == set(SIZES), "D1-D4 required")
    means, all_values = [], []
    for group, size in SIZES.items():
        rows = groups[group]
        ids = {f"{TASK}-{group}-{i:03}" for i in range(1, size + 1)}
        check(len(rows) == size and {r[0] for r in rows} == ids, f"wrong IDs in {group}")
        values = [v for _, v in rows]
        check(
            all(type(v) in (int, float) and v in (0, 0.25, 0.5, 0.75, 1) for v in values),
            "invalid score",
        )
        means.append(mean(values))
        all_values.extend(values)
    # The historical evaluator rounded D1-D4 before taking their average.
    rounded = round(sum(round(x, 4) for x in means) / 4, 4)
    check(isclose(record["reported_sas"], rounded, abs_tol=0.000051), "SAS mismatch")
    return means, mean(means), mean(all_values)


def usage(workers):
    check(bool(workers), "missing worker ledger")
    for role, tokens, usd in workers:
        check(role and type(tokens) is int and tokens >= 0, "invalid token count")
        check(type(usd) in (int, float) and isfinite(usd) and usd >= 0, "invalid cost")
    return sum(w[1] for w in workers), sum(w[2] for w in workers)


def extract_workers(run):
    def tokens(w):
        return next(
            (w["usage"][k] for k in ("total_tokens", "totalTokens", "tokens") if k in w["usage"]),
            None,
        )

    return [[w["role"], tokens(w), w["cost_usd"]] for w in run["workers"]]


def audit(doc, history=None):
    check(
        doc["scope"] == "initial-only"
        and set(doc) == {"schema", "scope", "task", "judge", "records"},
        "not an initial-only archive",
    )
    check(doc["task"] == TASK and set(doc["records"]) == set(MODES), "invalid task or modes")
    check(doc["judge"] == "openai/gpt-5.6-luna", "unexpected judge in local files")
    print(f"LOCAL RECORDS | {TASK} | {doc['judge']} | one saved solution per mode")
    results = {}
    for mode in MODES:
        row = doc["records"][mode]
        if history:
            stem = (history / row["source"]).resolve()
            check(stem.is_relative_to(history.resolve()) and stem.name == mode, "unexpected path")
            a = Path(str(stem) + ".json")
            b = Path(str(stem) + ".luna.sau-score.json")
            check([digest(a), digest(b)] == row["file_sha256"], "raw data changed")
            logs, report = read(a), read(b)
            check(logs["mode"] == mode and report["model"] == doc["judge"], "mode/judge mismatch")
            check(extract_workers(logs) == row["workers"], "changed usage")
            check(
                all(row[k] == v for k, v in parse_score(report).items()), "changed initial grades"
            )
            check((logs["task_id"] != TASK) == row["task_id_mismatch"], "task flag changed")
            check(
                any("network error" in w["text"].lower() for w in logs["workers"])
                == row["network_error"],
                "network flag changed",
            )
        means, _, _ = scores(row)
        tokens, usd = usage(row["workers"])
        sas = row["reported_sas"]
        flags = [k for k in ("network_error", "task_id_mismatch") if row[k]]
        print(f"{mode:12} SAS={sas:.4f}  tokens={tokens}  USD={usd:.6f}", *flags)
        results[mode] = dict(
            SAS=sas, groups=[round(x, 4) for x in means], tokens=tokens, usd=usd, flags=flags
        )
        if mode == "auto-swarm":
            for role, _, value in row["workers"]:
                print(f"  {role:38} {value:.6f} USD {value / usd:.1%}")
    print("No new model calls. No inference about independent repeats or published means.")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--history", type=Path, help="local benchmarks/science/out for raw verification"
    )
    args = parser.parse_args()
    audit(read(HERE / "initial.json"), args.history)
