"""Replay a fictional paper through the regular paper workflow in two processes."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pymupdf


EXAMPLE = Path(__file__).resolve().parent
ROOT = EXAMPLE.parents[1]


def make_source(source: Path) -> None:
    source.mkdir()
    article_file = source / "article.json"
    shutil.copyfile(EXAMPLE / "article.json", article_file)
    article = json.loads(article_file.read_text(encoding="utf-8"))
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((48, 60), article["title"], fontsize=16)
        for i, part in enumerate(article["paragraphs"]):
            y = 115 + 110 * i
            page.insert_text((48, y), part["head"], fontsize=13)
            page.insert_textbox((48, y + 15, 540, y + 100), part["paragraph"], fontsize=11)
        doc.save(source / "article.pdf")


def run_demo(output: Path) -> Path:
    output = output.resolve()
    if output.exists():
        raise FileExistsError(f"Choose a new demo directory: {output}")
    output.mkdir(parents=True)
    source, run = output / "demo-cedar", output / "run"
    make_source(source)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(map(str, (ROOT / "src", ROOT))),
           "PYTHONNOUSERSITE": "1", "PYTHONIOENCODING": "utf-8"}
    args = [sys.executable, str(ROOT / "run.py"), str(source), str(run),
            "--engine", "langgraph", "--provider", "replay", "--task-name", "Cedar-7 offline demo",
            "--paper-map-response", str(EXAMPLE / "planning_response.json"),
            "--task-response", f"T01={EXAMPLE / 'growth_response.json'}"]
    subprocess.run([*args, "--pause-after-plan"], check=True, cwd=ROOT, env=env)
    shutil.copyfile(run / "run_report.json", output / "paused.json")
    subprocess.run([*args, "--resume"], check=True, cwd=ROOT, env=env)
    subprocess.run([sys.executable, str(ROOT / "scripts/export_run_tables.py"), str(run),
                    "--view-only", "--review-schema", str(ROOT / "contracts/review/35_table_dictionary.json")],
                   check=True, cwd=ROOT, env=env)
    return run / "35_tables.html"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for the synthetic paper and all generated artifacts")
    print(run_demo(parser.parse_args().output))
