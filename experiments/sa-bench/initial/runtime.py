"""Export or restore only pinned source code and SA-Bench inputs. No credentials or binaries."""
import argparse
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from verify_initial import HERE, TASK, check, read

SCIENCE = Path("fedotmas-harness/benchmarks/science")
manifest = read(HERE / "sources.json")
FILES = dict(manifest["files"])
for filename, h in manifest["inputs"].items():
    FILES[(SCIENCE / "data" / "papers" / TASK / filename).as_posix()] = h


def checked(root, name, data):
    target = (root / name).resolve()
    check(target.is_relative_to(root), "invalid path")
    check(sha256(data).hexdigest() == FILES[name], "version mismatch: " + name)
    return target


def external(path):
    check(not any((p / ".git").exists() for p in (path, *path.parents)), "keep outside Git")


def export(destination):
    external(destination)
    root = Path(read(HERE / "local.json")["root"]).resolve()
    with ZipFile(destination, "x", ZIP_DEFLATED) as archive:
        for name in FILES:
            data = (root / name).read_bytes()
            checked(root, name, data)
            archive.writestr(name, data)
    print("Private runtime archive:", destination)


def restore(source, root):
    external(root)
    check(not root.exists(), "destination exists")
    with ZipFile(source) as archive:
        check(sorted(archive.namelist()) == sorted(FILES), "incorrect runtime archive")
        for name in FILES:
            data = archive.read(name)
            target = checked(root, name, data)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as f:
                f.write(data)
    print("Restored", len(FILES), "files. Run uv sync --frozen --python 3.12 in", root / SCIENCE)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--export", type=Path)
    operation.add_argument("--restore", type=Path)
    parser.add_argument("--dest", type=Path)
    args = parser.parse_args()
    if args.export:
        export(args.export.resolve())
    elif args.dest:
        restore(args.restore, args.dest.resolve())
    else:
        parser.error("--restore requires --dest")
