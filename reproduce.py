"""Пересчитать точность и расходы по сохранённым ответам, без API."""
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXTERNAL = ROOT / "experiments" / "external-v5"
ORIGINAL = ROOT / "experiments" / "original-vs-v5"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def check_json(actual, expected):
    if read_json(actual) != read_json(expected):
        raise ValueError(f"Пересчёт отличается от опубликованного {expected.name}")


def main():
    with tempfile.TemporaryDirectory(prefix="nir-") as folder:
        work = Path(folder)
        for name in ("external", "original"):
            with zipfile.ZipFile(ROOT / "data" / f"{name}.zip") as archive:
                archive.extractall(work / name)
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
        def run(script, *args):
            subprocess.run([sys.executable, str(script), *map(str, args)], env=env, check=True)
        run(EXTERNAL / "analyze.py", work / "external/main", work / "external.json")
        check_json(work / "external.json", EXTERNAL / "results.json")
        run(EXTERNAL / "paired_table.py", work / "external/main", work / "external-paired.csv")
        if (work / "external-paired.csv").read_text(encoding="utf-8-sig") != (EXTERNAL / "paired-results.csv").read_text(encoding="utf-8-sig"):
            raise ValueError("Не совпала таблица внешнего сравнения.")
        run(EXTERNAL / "diagnostics.py", work / "external", work / "camel.json")
        check_json(work / "camel.json", EXTERNAL / "diagnostics.json")
        run(ORIGINAL / "compare.py", work / "original", work)
        check_json(work / "results.json", ORIGINAL / "results.json")
        if (work / "paired.csv").read_text(encoding="utf-8-sig") != (ORIGINAL / "paired.csv").read_text(encoding="utf-8-sig"):
            raise ValueError("Не совпали парные ответы V5 и исходной версии.")
        print("OK: оба сравнения, дополнительная проверка CAMEL и парные ответы совпали.")


if __name__ == "__main__":
    main()
