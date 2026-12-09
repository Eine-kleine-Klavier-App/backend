"""Run every check of the rules at once and show what changed since the last run.

The sets are those of ``split.json``: the pieces of ``val`` in the fonts learned from, and those
of ``train`` in one font; the pieces of ``test`` are never read here. The pages are recognized
first, one after another, into the cache; the checks then run side by side and only read them."""

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Any

from omr.dataset.pages import SPLIT, find_pages, split_part
from omr.dataset.recognized_cache import recognized
from omr.read.networks import Networks, load_networks

_CHECKS: tuple[str, ...] = ("measures", "attributes", "notes", "timing", "voices")
# the fonts learned from, as their folders are named
_FONTS: tuple[str, ...] = (
    "Leland",
    "Bravura",
    "MuseJazz",
    "Gonville",
    "Finale_Maestro",
    "Finale_Broadway",
)


@dataclass(frozen=True, slots=True)
class _Set:
    name: str
    folders: Sequence[str]


def _numbers(*, value: Any, name: str = "") -> Iterator[tuple[str, int]]:
    """Every number of a result, by its path; the lists of examples are left out."""
    if isinstance(value, dict):
        for key, inner in value.items():
            yield from _numbers(value=inner, name=f"{name} {key}".strip())
    elif isinstance(value, int):
        yield name, value


def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path.home() / "PianoAppData/omr")
    parser.add_argument("--workers", type=int, default=6, help="checks run side by side")
    parser.add_argument("--pixel-model", type=Path, help="net.onnx of the pixels")
    parser.add_argument("--classifier", type=Path, help="calibrated.onnx of the signs")
    parser.add_argument("--results", type=Path, help="folder that keeps the numbers of a run")
    args: argparse.Namespace = parser.parse_args()
    data: Path = args.data
    pixel_model: Path = args.pixel_model or data / "models/full-2/net.onnx"
    classifier: Path = args.classifier or data / "models/signs-3/calibrated.onnx"
    cache: Path = data / "cache"
    results: Path = args.results or data / "checks"
    split: Path = SPLIT
    train: list[str] = sorted(split_part(split=split, part="train"))
    val: list[str] = sorted(split_part(split=split, part="val"))

    # read through the networks: pieces learned from, and pieces kept for checking
    network_sets: tuple[_Set, ...] = (
        _Set(name="training", folders=[f"v2/annotations/Leland/{piece}" for piece in train]),
        _Set(
            name="val",
            folders=[f"v2/annotations/{font}/{piece}" for font in _FONTS for piece in val],
        ),
    )
    # read from the labels: what the rules do when recognition makes no mistake
    labels: _Set = _Set(
        name="labels", folders=[f"v2/annotations/Leland/{piece}" for piece in (*train, *val)]
    )
    results.mkdir(parents=True, exist_ok=True)
    started: float = perf_counter()

    networks: Networks = load_networks(pixel_model=pixel_model, classifier=classifier)
    pages: list[Path] = [
        page
        for item in network_sets
        for page in find_pages(
            sources=[data / folder for folder in item.folders], excluded_fonts=()
        )
    ]
    for number, page in enumerate(pages, start=1):
        recognized(path=page, networks=networks, cache=cache)
        if number % 50 == 0 or number == len(pages):
            print(f"recognized {number} of {len(pages)} pages", flush=True)

    # (name of the result, command)
    jobs: list[tuple[str, list[str]]] = []
    for check, item, through_network in (
        *((check, item, True) for item in network_sets for check in _CHECKS),
        *((check, labels, False) for check in _CHECKS),
    ):
        name: str = f"{check}-{item.name}"
        command: list[str] = [sys.executable, "-B", "-m", f"omr.evaluate.{check}"]
        command.extend(str(data / folder) for folder in item.folders)
        if through_network:
            command.extend(
                (
                    f"--pixel-model={pixel_model}",
                    f"--classifier={classifier}",
                    f"--cache={cache}",
                )
            )
        command.append(f"--output={results / f'{name}.new.json'}")
        jobs.append((name, command))

    def run(job: tuple[str, list[str]]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            job[1],
            capture_output=True,
            text=True,
            # one thread each: side by side they would only get in each other's way
            env={**os.environ, "OMP_NUM_THREADS": "1"},
        )

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        finished: list[subprocess.CompletedProcess[str]] = list(pool.map(run, jobs))

    failed: int = 0
    compared: int = 0
    changes: list[str] = []
    for (name, _), done in zip(jobs, finished, strict=True):
        print(f"== {name}")
        if done.returncode:
            failed += 1
            print(done.stderr.strip()[-2000:])
            continue
        for line in done.stdout.splitlines():
            if not line.startswith("  wrong:"):
                print(line)
        fresh: Path = results / f"{name}.new.json"
        last: Path = results / f"{name}.json"
        if last.is_file():
            compared += 1
            before: dict[str, int] = dict(_numbers(value=json.loads(last.read_text())))
            after: dict[str, int] = dict(_numbers(value=json.loads(fresh.read_text())))
            changes.extend(
                f"{name}: {key} {before.get(key, 0)} -> {after.get(key, 0)}"
                for key in sorted({*before, *after})
                if before.get(key, 0) != after.get(key, 0)
            )
        fresh.replace(last)

    if not compared:
        print("\nno earlier run to compare with")
    else:
        print(
            "\nchanged since the last run:" if changes else "\nnothing changed since the last run"
        )
    for change in changes:
        print(f"  {change}")
    print(f"{perf_counter() - started:.0f} s, {failed} checks failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
