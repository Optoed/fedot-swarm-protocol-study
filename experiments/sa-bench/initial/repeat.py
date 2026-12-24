"""Verify the archived solutions and run their numerical experiments without a model."""
import argparse
import csv
import hashlib
import json
import subprocess
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
PLAN = json.loads((BASE / "plan.json").read_text(encoding="utf-8"))
IMAGE = PLAN["docker_image"]
SOURCES = PLAN["input_files"]
COMPARATOR = (BASE / "compare_csv.py").read_text(encoding="utf-8")


def unpack(folder):
    expected = {f"{mode}/{p}": h for mode, files in SOURCES.items() for p, h in files.items()}
    with zipfile.ZipFile(BASE / "solutions.zip") as z:
        if sorted(z.namelist()) != sorted(expected):
            raise ValueError("Unexpected archive contents")
        for name, digest in expected.items():
            path = (folder / name).resolve()
            if not path.is_relative_to(folder.resolve()):
                raise ValueError("Invalid path")
            data = z.read(name)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("Archive mismatch: " + name)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as f:
                f.write(data)


def execute(job, folder, image):
    mode = job["mode"]
    command = ["python3", "-B"]
    if job["reference"]:
        command += ["-c", COMPARATOR, job["reference"], job["output"]]
    command += job["command"]
    args = [
        "docker", "run", "--rm", "--pull=never", "--network", "none", "--read-only",
        "--security-opt", "no-new-privileges", "--cap-drop", "ALL", "--pids-limit", "120",
        "--memory", "1200m", "--cpus", "2",
        "--tmpfs", "/tmp:rw,nosuid,nodev,size=300m,mode=1777",
        "--mount", f"type=bind,source={folder / mode},target=/input,readonly", "-w", "/tmp",
        image, "timeout", "900", "sh", "-ec",
        'cp -R /input /tmp/repo && cd /tmp/repo && exec "$@"', "case", *command,
    ]
    print(f"Running {mode}: {job['name']}", flush=True)
    result = subprocess.run(args, text=True, capture_output=True, encoding="utf-8", errors="replace")
    record = dict(name=job["name"], mode=mode, exit_code=result.returncode)
    if job["reference"] and result.stdout.strip() and result.returncode in (0, 2):
        comparison = json.loads(result.stdout.strip().splitlines()[-1])
        record["comparison"] = comparison
        if comparison["old_sha256"] != SOURCES[mode][job["reference"]]:
            raise RuntimeError("Incorrect reference digest")
        if not comparison["bytes_equal"] and not record["exit_code"]:
            record["exit_code"] = 2
    record["stdout_tail"] = result.stdout[-950:]
    record["stderr_tail"] = result.stderr[-1300:]
    print(f"{job['name']}: exit {record['exit_code']}", flush=True)
    return record



def main():
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--all", action="store_true", help="Run all cases for the two CSV-producing solutions")
    group.add_argument("--diagnostics", action="store_true", help="Run the separate single-agent diagnostics")
    group.add_argument("--check", action="store_true", help="Verify all input checksums, no Docker")
    group.add_argument("--case", action="append", choices=[j["name"] for j in PLAN["jobs"]])
    p.add_argument("--parallel", type=int, choices=(1, 2, 3), default=1)
    p.add_argument("--image", default=IMAGE, help="Existing local image. Default is the pinned ID")
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    selected = args.case or ["pipeline", "auto", "p1b", "a1b"]
    jobs = [j for j in PLAN["jobs"] if (
        (j["mode"] != "single") if args.all else
        (j["mode"] == "single") if args.diagnostics else j["name"] in selected
    )]
    jobs.sort(key=lambda j: j["name"] not in {"a1a", "p1afixed", "p1atheory"})
    with tempfile.TemporaryDirectory(prefix="sas-") as tmp:
        folder = Path(tmp).resolve()
        unpack(folder)
        print("All archived inputs verified.", flush=True)
        if args.check:
            return
        image = subprocess.check_output(
            ["docker", "image", "inspect", "--format", "{{.Id}}", args.image], text=True
        ).strip()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        out = (args.out or BASE / "reports" / stamp).resolve()
        out.mkdir(parents=True, exist_ok=False)
        meta = dict(image=image, pinned_image=image == IMAGE, cases=[j["name"] for j in jobs])
        (out / "run.json").write_text(json.dumps(meta, indent=2), encoding="utf8")
        print("Report:", out, "Pinned image:", image == IMAGE, flush=True)
        failed = []
        total = matches = rows = 0
        with (out / "docker.jsonl").open("x", encoding="utf8") as log, (
            out / "comparison.csv"
        ).open("x", encoding="utf8", newline="") as table, ThreadPoolExecutor(args.parallel) as pool:
            writer = csv.writer(table)
            writer.writerow(["mode", "reference", "archive_rows", "new_rows", "archive_sha256",
                             "new_sha256", "identical_bytes", "unequal_rows"])
            futures = [(job, pool.submit(execute, job, folder, image)) for job in jobs]
            for job, fut in futures:
                record = fut.result()
                log.write(json.dumps(record) + "\n")
                log.flush()
                if record["exit_code"]:
                    failed.append(job["name"])
                if job["reference"]:
                    total += 1
                    c = record.get("comparison", {})
                    good = bool(c.get("bytes_equal")) and record["exit_code"] == 0
                    matches += good
                    rows += c["new_rows"] if good else 0
                    writer.writerow([job["mode"], job["reference"], c.get("old_rows"),
                                     c.get("new_rows"), c.get("old_sha256"), c.get("new_sha256"),
                                     good, c.get("unequal")])
                    table.flush()
        print(f"{matches}/{total} CSV byte matches, {rows} matching data rows.")
        if failed or matches != total:
            raise SystemExit(f"Inspect {out}. Failed: {failed}")


if __name__ == "__main__":
    main()
