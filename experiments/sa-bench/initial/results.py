"""Validate all nine original-runner outputs. Statistics are never padded with old scores."""
import argparse
import csv
from pathlib import Path
from statistics import mean, stdev

from verify_initial import (HERE, MODES, TASK, check, digest, extract_workers,
                            parse_score, read, scores, usage)

GENERATOR = "qwen/qwen3.8-flash"
JUDGE = "openai/gpt-5.6-luna"
CHAIN = ["paper analyst", "implementation engineer", "verification engineer"]
RUNS = [(n, mode) for n in range(1, 4) for mode in MODES]
PINS = read(HERE / "sources.json")


def files(folder):
    result = {}
    for p in folder.rglob("*"):
        check(not p.is_symlink(), "unexpected link")
        if p.is_file():
            result[p.relative_to(folder).as_posix()] = digest(p)
    return result


def workspace(out, n, mode):
    return out / f"trial-{n:02d}" / TASK / mode


def check_workspace(w):
    check(digest(w / "TASK.md") == PINS["task"], "changed task")
    check(files(w / "paper") == PINS["paper"], "changed article or leaked answer key")


def generation(w):
    check_workspace(w)
    run = read(w.with_suffix(".json"))
    mode = w.name
    check(run["mode"] == mode, "mode mismatch")
    # The original run_single stores the workspace name in task_id.
    check(run["task_id"] == TASK or (mode == "single" and run["task_id"] == "single"),
          "task mismatch")
    ledger = extract_workers(run)
    tokens, usd = usage(ledger)
    check(tokens > 0 and usd > 0, "no usable cost or token ledger")
    expected = ["sole reproducer"] if mode == "single" else CHAIN
    if mode == "auto-swarm":
        roles = read(w / "ROLES.json")["roles"]
        check(2 <= len(roles) <= 5 and all(r["mission"].strip() for r in roles),
              "invalid swarm plan")
        expected = ["swarm architect", *(r["name"] for r in roles), "integration repair lead"]
    check([x[0] for x in ledger] == expected, "incomplete or incorrect roles")
    check("wall-clock limit reached" not in run["outcome"].lower(), "time limit")
    sessions = []
    for worker in run["workers"]:
        check(worker["stop_reason"] == "end_turn", "incomplete worker")
        check("network error" not in worker["text"].lower(), "worker network error")
        check(bool(worker["session_id"]), "missing worker session")
        sessions.append(worker["session_id"])
    check(any((w / "repo").rglob("*.py")), "missing implementation")
    return tokens, usd, sessions


def score_row(w, n):
    tokens, usd, sessions = generation(w)
    score = read(w.with_suffix(".sau-score.json"))
    check(score["model"] == JUDGE, "incorrect judge")
    check(Path(score["repo_path"]).resolve() == (w / "repo").resolve(), "wrong solution scored")
    raw = parse_score(score)
    groups, _, by_claim = scores(raw)
    for dim, value in zip(("D1", "D2", "D3", "D4"), groups):
        check(score["dimensions"][dim]["score"] == round(value, 4), "dimension mismatch")
    complete = sum(v == 1 for g in raw["claims"].values() for _, v in g)
    row = dict(trial=n, mode=w.name, generator=GENERATOR, judge=JUDGE, SAS=raw["reported_sas"],
               mean_22=by_claim, full_22=complete, tokens=tokens, agent_usd=usd)
    row.update({f"D{i}": round(v, 4) for i, v in enumerate(groups, 1)})
    return row, sessions


def receipt(w):
    result = dict(run=digest(w.with_suffix(".json")), score=digest(w.with_suffix(".sau-score.json")),
                  code=files(w / "repo"), sources=digest(HERE / "sources.json"))
    if w.name == "auto-swarm":
        result["roles"] = digest(w / "ROLES.json")
    return result


def validate(rows):
    check([(r["trial"], r["mode"]) for r in rows] == RUNS, "need 3 trials per mode")
    check(all(r["generator"] == GENERATOR and r["judge"] == JUDGE for r in rows),
          "mixed models")


def statistics(rows):
    validate(rows)
    initial = read(HERE / "initial.json")["records"]
    summary = []
    for mode in MODES:
        old = initial[mode]
        old_groups, _, old_mean = scores(old)
        old_tokens, old_usd = usage(old["workers"])
        reference = dict(SAS=old["reported_sas"], mean_22=old_mean, tokens=old_tokens,
                         agent_usd=old_usd, full_22=sum(v == 1 for g in old["claims"].values()
                                                      for _, v in g))
        reference.update({f"D{i}": round(v, 4) for i, v in enumerate(old_groups, 1)})
        for key, baseline in reference.items():
            xs = [r[key] for r in rows if r["mode"] == mode]
            summary.append(dict(mode=mode, metric=key, n=len(xs), mean=mean(xs),
                                sample_sd=stdev(xs), minimum=min(xs), maximum=max(xs),
                                original_one=baseline, delta_from_original=mean(xs)-baseline))
    return summary


def save_csv(path, records):
    with path.open("w", encoding="utf8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)


def summarize(out):
    meta = read(out / "series.json")
    check(meta["live"] is True and meta["task"] == TASK, "dry or wrong task")
    check(meta["generator"] == GENERATOR and meta["judge"] == JUDGE, "wrong settings")
    check(meta["sources"] == digest(HERE / "sources.json"), "changed source version")
    check(meta["image"] == read(HERE / "plan.json")["docker_image"], "changed image")
    rows, seen = [], set()
    for n, mode in RUNS:
        w = workspace(out, n, mode)
        check(read(w.with_suffix(".verified.json")) == receipt(w), "modified run")
        row, sessions = score_row(w, n)
        for sid in sessions:
            check(sid not in seen, "reused worker session")
            seen.add(sid)
        rows.append(row)
    summary = statistics(rows)
    save_csv(out / "trials.csv", rows)
    save_csv(out / "summary.csv", summary)
    for r in summary:
        if r["metric"] in ("SAS", "mean_22", "agent_usd"):
            print("{mode:12} {metric:10} n=3  mean={mean:.6f}  sd={sample_sd:.6f}  "
                  "min={minimum:.6f}  max={maximum:.6f}".format(**r))
    print("Recorded generation spend (USD, excluding judge):", sum(r["agent_usd"] for r in rows))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    summarize(p.parse_args().out.resolve())
