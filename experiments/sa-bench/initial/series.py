"""Nine new SA-Bench trials. Default is a local rehearsal. Only --live spends credits."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from results import (GENERATOR, HERE, JUDGE, PINS, RUNS, TASK, check, check_workspace, digest,
                     files, generation, read, receipt, score_row, summarize, workspace)

IMAGE = read(HERE / "plan.json")["docker_image"]
API = "https://openrouter.ai/api/v1/"


def dump(path, value):
    with path.open("x", encoding="utf8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)


def verify_checkout(root, binary):
    for relative, expected in PINS["files"].items():
        check(digest(root / relative) == expected, "source changed: " + relative)
    check(digest(binary) == PINS["markov"], "wrong Markov executable")
    runner = root / "fedotmas-harness/benchmarks/science"
    check(files(runner / "data/papers" / TASK) == PINS["inputs"], "input set changed")
    image = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", IMAGE],
                                    text=True, timeout=90).strip()
    check(image == IMAGE, "wrong image")
    return runner


def verify_imports(root):
    import fedotmas
    import fedotmas_science
    import markov_sdk
    import sa_bench
    for package in (fedotmas, fedotmas_science, markov_sdk, sa_bench):
        p = Path(package.__file__).resolve()
        check(p.is_relative_to(root) and p.relative_to(root).as_posix() in PINS["files"],
              "venv imports a different checkout: " + package.__name__)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def access(config):
    from dotenv import dotenv_values
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key and config.get("env_file"):
        key = dotenv_values(config["env_file"], interpolate=False).get("OPENROUTER_API_KEY")
    check(bool(key), "No OPENROUTER_API_KEY in the environment or configured file")
    opener = urllib.request.build_opener(NoRedirect())

    def request(name):
        headers = {} if name == "models" else {"Authorization": "Bearer " + key}
        req = urllib.request.Request(API + name, headers=headers)
        try:
            with opener.open(req, timeout=30) as response:
                return json.load(response)["data"]
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"OpenRouter {name} HTTP {exc.code}") from None

    ids = {m["id"] for m in request("models")}
    check({GENERATOR, JUDGE} <= ids, "Requested models unavailable. No substitution.")
    cap = request("key").get("limit_remaining")
    credits = request("credits")
    remaining = credits["total_credits"] - credits["total_usage"]
    print("Models listed. Key accepted. Positive balance:", remaining > 0,
          "Key covers historical generation estimate:", cap is None or cap >= 9.36)
    check(remaining > 0 and (cap is None or cap > 0), "No spendable OpenRouter credits")
    if remaining < 9.36 or (cap is not None and cap < 9.36):
        print("Warning: less than historical generation estimate. Judge billed separately.")
    return key


def command(runner, binary, out, n, mode, live):
    # Original runner has no --run-id, --repair-rounds or --max-cost-usd.
    cmd = [sys.executable, "-B", "-m", "fedotmas_science.run",
           "--mode", mode, "--task", TASK, "--model", GENERATOR,
           "--network", "none", "--image", IMAGE, "--timeout-seconds", "14400",
           "--out", str(out / f"trial-{n:02d}"), "--data-dir", str(runner / "data"),
           "--markov-binary", str(binary), "--score", "none"]
    if not live:
        cmd.append("--dry-run")
    return cmd


def check_inputs(runner):
    from fedotmas_science.orchestrate import load_task, prepare_workspace
    from fedotmas_science.sabench import stage_materials
    task = load_task(runner / "tasks.json", TASK, require_source=True)
    with tempfile.TemporaryDirectory(prefix="sa-input-") as tmp:
        stage_materials(runner / "data", Path(tmp), task)
        prepare_workspace(Path(tmp), task)
        check_workspace(Path(tmp))
    return task


def run(out, runner, binary, task, live):
    from fedotmas_science.sabench import stage_materials
    from fedotmas_science.sabench_score import score_repository

    check(not any((p / ".git").exists() for p in (out, *out.parents)), "outputs must be outside Git")
    check(not (os.name == "nt" and out.parts[1:2] and out.parts[1].lower() == "workspace"),
          "Windows Markov needs a path outside the drive's workspace folder")
    commands = [command(runner, binary, out, n, m, live) for n, m in RUNS]
    out.mkdir(parents=True, exist_ok=False)
    dump(out / "series.json", dict(task=TASK, live=live, generator=GENERATOR, judge=JUDGE,
         image=IMAGE, backend="Markov", python=sys.version, sources=digest(HERE / "sources.json"),
         revision=PINS["revision"], commands=commands, judge_phase="after generation validation"))
    print("Directory:", out, flush=True)
    for (n, mode), cmd in zip(RUNS, commands):
        w = workspace(out, n, mode)
        check(not w.exists() and not w.with_suffix(".json").exists(), "dirty trial")
        label = f"{n:02d}-{mode}"
        print("live" if live else "dry-run", label, flush=True)
        with (out / (label + ".log")).open("xb") as f:
            subprocess.run(cmd, cwd=runner, stdout=f, stderr=subprocess.STDOUT, check=True)
        if not live:
            stage_materials(runner / "data", w, task)
            check_workspace(w)
            check(not any((w / "repo").iterdir()), "dry run produced a solution")
            continue
        generation(w)
        report = w.with_suffix(".sau-score.json")
        check(not report.exists() and not (w.parent / f".{report.stem}.cache").exists(),
              "unexpected previous evaluation")
        score_repository(paper_id=TASK, repo=w / "repo", data_dir=runner / "data/papers",
                         output=report, mode="llm", judge_model=JUDGE)
        row, _ = score_row(w, n)
        dump(w.with_suffix(".verified.json"), receipt(w))
        print(label, "SAS", row["SAS"], "worker USD", row["agent_usd"], flush=True)
    if live:
        summarize(out)
    else:
        print("9 dry runs verified. No model calls, solutions or scores.")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    choice = p.add_mutually_exclusive_group()
    choice.add_argument("--preflight", action="store_true", help="check key, models and funds only")
    choice.add_argument("--live", action="store_true", help="pay for nine generations and assessments")
    p.add_argument("--config", type=Path, default=HERE / "local.json")
    p.add_argument("--out", type=Path, help="new directory outside any repository")
    args = p.parse_args()
    config = read(args.config)
    root = Path(config["root"]).resolve()
    binary = Path(config["binary"]).resolve()
    runner = root / "fedotmas-harness/benchmarks/science"
    python = runner / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if Path(sys.executable).absolute() != python.absolute():
        return subprocess.call([str(python), "-B", str(HERE / "series.py"), *sys.argv[1:]])
    verify_checkout(root, binary)
    verify_imports(root)
    task = check_inputs(runner)
    print("Verified inputs, sources, runtime, Markov and Docker image.", flush=True)
    if args.preflight or args.live:
        key = access(config)
        if args.preflight:
            print("Ready for live launch. No inference requested.")
            return 0
        os.environ["OPENROUTER_API_KEY"] = key
    utc = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    name = ("live-" if args.live else "dry-") + utc
    dest = (args.out or Path(tempfile.gettempdir()) / "sa-runs" / name).resolve()
    run(dest, runner, binary, task, args.live)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"Stopped: {exc}")
