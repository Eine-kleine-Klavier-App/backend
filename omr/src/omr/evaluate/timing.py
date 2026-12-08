"""Compare the starts of the notes read from whole pieces with their labels: how many notes and
whole measures start right, and how many wrong measures carry no doubt."""

import argparse
import json
from collections import Counter
from collections.abc import Mapping
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from omr.dataset.export.export_folder import export_of
from omr.evaluate.heads import LabelledHead, labelled_heads, read_near
from omr.evaluate.pieces import (
    LabelledPiece,
    add_page_flags,
    pages_and_networks,
    pages_by_piece,
    read_labelled_piece,
)
from omr.evaluate.truth import true_notes
from omr.read.networks import Networks


def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    add_page_flags(parser=parser)
    args: argparse.Namespace = parser.parse_args()
    paths: list[Path]
    networks: Networks | None
    paths, networks = pages_and_networks(parser=parser, args=args)

    pieces: dict[Path, list[Path]] = pages_by_piece(paths=paths)
    notes: Counter[str] = Counter()
    # measures with tuplets are counted apart from the plain ones
    measures: dict[str, Counter[str]] = {"plain": Counter(), "with a tuplet": Counter()}
    examples: list[dict[str, Any]] = []
    for folder, ordered in pieces.items():
        piece: LabelledPiece = read_labelled_piece(
            folder=folder, paths=ordered, networks=networks, cache=args.cache
        )
        export: Path = export_of(labels=folder)
        tuplets: set[str] = {
            number
            for (number, *_), (_, tuplet) in true_notes(export=export).notes.items()
            if tuplet
        }

        for path, page, item in zip(ordered, piece.pages, piece.reading.pages, strict=True):
            # every read note with its start and the number of its measure on the page
            placed: list[tuple[float, float, Fraction, int]] = [
                (note.x, note.y, start, number)
                for number, (measure, timed) in enumerate(zip(item.notes, item.times, strict=True))
                for note, start in zip(measure.notes, timed.notes, strict=True)
            ]
            spots: NDArray[np.float64] = np.array(
                [(x, y) for x, y, _, _ in placed], dtype=np.float64
            ).reshape(-1, 2)
            heads: Mapping[int, LabelledHead] = labelled_heads(
                page_data=piece.annotations["pages"][int(path.stem.rpartition("-")[2]) - 1],
                scale=page.scale,
            )

            # of each true measure: whether all its heads start right, and the read measures its
            # heads fell in
            right: dict[str, bool] = {}
            read_in: dict[str, set[int]] = {}
            for head in heads.values():
                expected: set[Fraction] = {Fraction(label["onset"]) for label in head.notes}
                near: list[int] = read_near(spots=spots, centre=head.centre)
                good: bool = {placed[number][2] for number in near} == expected
                bar: str = head.notes[-1]["measure"]
                notes["all"] += len(expected)
                notes["right"] += len(expected) if good else 0
                right[bar] = right.get(bar, True) and good
                read_in.setdefault(bar, set()).update(placed[number][3] for number in near)

            for bar, good in right.items():
                group: Counter[str] = measures["with a tuplet" if bar in tuplets else "plain"]
                marked: bool = any(item.times[number].doubts for number in read_in[bar])
                group["all"] += 1
                group["right"] += good
                group["right but marked"] += good and marked
                group["wrong and marked"] += not good and marked
                group["wrong and not marked"] += not good and not marked
                if not good and not marked:
                    examples.append({"page": str(path), "measure": bar})

    print(f"{len(pieces)} pieces")
    print(f"  notes starting right: {notes['right']} of {notes['all']}")
    for name, group in measures.items():
        if group["all"]:
            print(
                f"  measures {name}: {group['right']} of {group['all']} right"
                f" ({group['right but marked']} of them marked);"
                f" wrong: {group['wrong and marked']} marked,"
                f" {group['wrong and not marked']} not marked"
            )
    if args.output:
        args.output.write_text(
            json.dumps({"notes": notes, "measures": measures, "examples": examples}, indent=2)
            + "\n",
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
