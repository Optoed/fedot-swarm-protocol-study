"""Run within Docker. Recompute into an absent directory and compare both bytes and rows."""
import csv
import hashlib
import json
import subprocess
import sys
from pathlib import Path


def rows(path):
    with path.open(encoding="utf8", newline="") as f:
        return list(csv.reader(f))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


old, new = map(Path, sys.argv[1:3])
if new.parent.exists():
    sys.exit("Refusing to reuse previous outputs")
result = subprocess.run([sys.executable, "-B", *sys.argv[3:]], capture_output=True, text=True)
if result.returncode:
    sys.exit((result.stdout + result.stderr)[-1600:])
a, b = rows(old), rows(new)
print(json.dumps(dict(
    old_sha256=digest(old), new_sha256=digest(new), old_rows=len(a)-1, new_rows=len(b)-1,
    rows_equal=a == b, bytes_equal=old.read_bytes() == new.read_bytes(),
    unequal=sum(i != j for i, j in zip(a, b)) + abs(len(a)-len(b)),
)))
if a != b:
    sys.exit(2)
