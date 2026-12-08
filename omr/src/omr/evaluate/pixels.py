"""Run networks of pixels over whole pages and count what each gets right: per layer, per head
and, for each piece of music, the signs lost and made up. Weights are picked on the pieces of
``val`` by that last count, so that a long piece weighs no more than a short one."""

import argparse
import json
from collections import Counter
from pathlib import Path
from time import perf_counter
from typing import Any

import cv2
import numpy as np
import onnxruntime  # type: ignore[import-untyped]
from numpy.typing import NDArray

from omr.dataset.pages import (
    SPLIT,
    LabelledPage,
    Sign,
    find_pages,
    load_page,
    match_signs,
    page_marks,
    read_signs,
    split_part,
)
from omr.read.layers import Layer
from omr.read.marks import Mark
from omr.read.networks import load_pixels, paint

# how far a found notehead centre may lie from the true one, in pixels
_HEAD_TOLERANCE: float = 2.0
# a pixel and its eight neighbours: a line of a pixel or two shifted by one is still found
_NEAR: NDArray[np.uint8] = np.ones((3, 3), dtype=np.uint8)
# the layers by name, and stems and barlines also as one, as the rules take them
_PLANES: tuple[tuple[str, tuple[Layer, ...]], ...] = (
    *((layer.value, (layer,)) for layer in Layer),
    ("stem or barline", (Layer.STEM, Layer.BARLINE)),
)


def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path, nargs="+", help="page-N.npz files or folders")
    parser.add_argument(
        "--model",
        type=Path,
        action="append",
        required=True,
        help="net.onnx written by train.export; may be given several times",
    )
    parser.add_argument("--exclude-font", action="append", default=[], help="font left out")
    parser.add_argument(
        "--split",
        type=Path,
        default=SPLIT,
        help="the pieces of each part",
    )
    parser.add_argument("--part", choices=("train", "val", "test"), help="only its pieces")
    parser.add_argument(
        "--open-test",
        action="store_true",
        help="allow pages of the test pieces; only totals are shown for them",
    )
    parser.add_argument("--output", type=Path, help="file for the numbers as JSON")
    args: argparse.Namespace = parser.parse_args()

    try:
        pages: list[Path] = find_pages(
            sources=args.sources,
            excluded_fonts=args.exclude_font,
            pieces=split_part(split=args.split, part=args.part) if args.part else None,
        )
        test: frozenset[str] = split_part(split=args.split, part="test")
    except ValueError as error:
        parser.error(str(error))
    opens_test: bool = any(path.parent.name in test for path in pages)
    if opens_test and not args.open_test:
        parser.error("Pages of test pieces are given: they are opened only with --open-test.")
    nets: list[onnxruntime.InferenceSession] = []
    for model in args.model:
        try:
            nets.append(load_pixels(path=model))
        except ValueError as error:
            parser.error(f"{model}: {error}")

    # for each model: right, wrongly found and missed pixels of each plane ...
    counts: NDArray[np.int64] = np.zeros((len(nets), len(_PLANES), 3), dtype=np.int64)
    # ... found pixels near a true one and true pixels near a found one ...
    near_counts: NDArray[np.int64] = np.zeros((len(nets), len(_PLANES), 2), dtype=np.int64)
    # ... head centres true, found and matched ...
    heads: NDArray[np.int64] = np.zeros((len(nets), 3), dtype=np.int64)
    # ... and, by piece of music, its signs and those lost and made up
    by_piece: list[dict[str, Counter[str]]] = [{} for _ in nets]
    started: float = perf_counter()
    for number, path in enumerate(pages, start=1):
        page: LabelledPage = load_page(path=path)
        signs: list[Sign] = read_signs(path=path, page=page)
        for model_number, net in enumerate(nets):
            found_layers: NDArray[np.bool_]
            centres: NDArray[np.float64]
            found_layers, centres = paint(pixels=net, ink=page.ink)
            found_layers &= page.known

            for index, (_, planes) in enumerate(_PLANES):
                rows: list[int] = [list(Layer).index(layer) for layer in planes]
                truth: NDArray[np.bool_] = (page.targets[rows] >= 128).any(axis=0) & page.known
                found: NDArray[np.bool_] = found_layers[rows].any(axis=0)
                counts[model_number, index] += (
                    int((found & truth).sum()),
                    int((found & ~truth).sum()),
                    int((~found & truth).sum()),
                )
                near_truth: NDArray[np.bool_] = cv2.dilate(truth.astype(np.uint8), _NEAR) > 0
                near_found: NDArray[np.bool_] = cv2.dilate(found.astype(np.uint8), _NEAR) > 0
                near_counts[model_number, index] += (
                    int((found & near_truth).sum()),
                    int((truth & near_found).sum()),
                )

            # each true head takes the nearest found centre still free
            free: NDArray[np.bool_] = np.ones(len(centres), dtype=bool)
            for head in page.heads:
                if not free.any():
                    break
                distances: NDArray[np.float64] = np.where(
                    free, np.linalg.norm(centres - head, axis=1), np.inf
                )
                nearest: int = int(distances.argmin())
                if distances[nearest] <= _HEAD_TOLERANCE:
                    free[nearest] = False
                    heads[model_number, 2] += 1
            heads[model_number, :2] += (len(page.heads), len(centres))

            marks: list[Mark] = page_marks(page=page, layers=found_layers, heads=centres)
            matches: list[int | None] = match_signs(marks=marks, signs=signs)
            by_piece[model_number].setdefault(path.parent.name, Counter()).update(
                signs=len(signs),
                lost=len(signs) - len({match for match in matches if match is not None}),
                # each dash of an octave line or a pedal line and each half of a tuplet bracket
                # is a mark of its own and no sign: not counted
                extra=sum(
                    match is None
                    and mark.layer not in (Layer.OCTAVE_LINE, Layer.TUPLET, Layer.PEDAL)
                    for mark, match in zip(marks, matches, strict=True)
                ),
            )
        if number % 50 == 0 or number == len(pages):
            print(f"read {number} of {len(pages)} pages", flush=True)

    results: dict[str, dict[str, Any]] = {}
    for model_number, model in enumerate(args.model):
        layers: dict[str, dict[str, float | None]] = {}
        for index, (name, _) in enumerate(_PLANES):
            right: int
            wrong: int
            missed: int
            right, wrong, missed = counts[model_number, index].tolist()
            found_near: int
            truth_near: int
            found_near, truth_near = near_counts[model_number, index].tolist()
            precision: float | None = found_near / (right + wrong) if right + wrong else None
            recall: float | None = truth_near / (right + missed) if right + missed else None
            layers[name] = {
                "f1": 2 * right / (2 * right + wrong + missed) if right + wrong + missed else None,
                "precision_1px": precision,
                "recall_1px": recall,
            }
        rates: dict[str, dict[str, float]] = {
            piece: {
                "signs": held["signs"],
                "lost per 1000": 1000 * held["lost"] / max(1, held["signs"]),
                "extra per 1000": 1000 * held["extra"] / max(1, held["signs"]),
            }
            for piece, held in sorted(by_piece[model_number].items())
        }
        wrong_of: dict[str, float] = {
            piece: rate["lost per 1000"] + rate["extra per 1000"] for piece, rate in rates.items()
        }
        true_heads: int
        found_heads: int
        matched: int
        true_heads, found_heads, matched = heads[model_number].tolist()
        results[str(model)] = {
            "score": sum(wrong_of.values()) / len(wrong_of),
            "lost per 1000": sum(rate["lost per 1000"] for rate in rates.values()) / len(rates),
            "extra per 1000": sum(rate["extra per 1000"] for rate in rates.values()) / len(rates),
            "worst": max(wrong_of.values()),
            "heads": {
                "precision": matched / found_heads if found_heads else None,
                "recall": matched / true_heads if true_heads else None,
            },
            "layers": layers,
        }
        # the test pieces are not looked at one by one: what is seen of one gets fitted to
        if not opens_test:
            results[str(model)]["pieces"] = rates

        shown: dict[str, Any] = results[str(model)]
        print(
            f"{model}: lost and extra {shown['score']:.2f} per 1000"
            f" (lost {shown['lost per 1000']:.2f}, extra {shown['extra per 1000']:.2f},"
            f" worst piece {shown['worst']:.1f}),"
            f" heads {shown['heads']['precision']:.4f} / {shown['heads']['recall']:.4f}"
        )
    best: str = min(results, key=lambda name: float(results[name]["score"]))
    print(f"best: {best}")
    print(f"{len(pages)} pages, {len(nets)} models, {perf_counter() - started:.0f} s")
    if args.output:
        args.output.write_text(
            json.dumps({"pages": len(pages), "best": best, "models": results}, indent=2) + "\n",
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
