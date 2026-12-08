"""Count how many signs are named right: on marks of the labels, and on marks of what the
network of pixels painted."""

import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from omr.dataset.pages import (
    LabelledPage,
    Sign,
    find_pages,
    load_page,
    match_signs,
    page_marks,
    read_signs,
)
from omr.read.kinds import Kind
from omr.read.layers import Layer
from omr.read.marks import Mark
from omr.read.networks import Networks, load_networks
from omr.read.page import prepare_page
from omr.read.recognized import RecognizedPage, name_marks, recognize_page


def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("classifier", type=Path, help="the classifier's .onnx")
    parser.add_argument("pixel_model", type=Path, help="the pixel network's .onnx")
    parser.add_argument("sources", type=Path, nargs="+", help="page-N.npz files or folders")
    parser.add_argument("--exclude-font", action="append", default=[], help="font left out")
    parser.add_argument("--output", type=Path, help="file for the numbers as JSON")
    args: argparse.Namespace = parser.parse_args()

    try:
        pages: list[Path] = find_pages(sources=args.sources, excluded_fonts=args.exclude_font)
    except ValueError as error:
        parser.error(str(error))
    try:
        networks: Networks = load_networks(pixel_model=args.pixel_model, classifier=args.classifier)
    except ValueError as error:
        parser.error(str(error))

    # by kind: signs, their label marks, those named right, signs the network's marks give
    # and those of them named right
    signs_total: Counter[Kind] = Counter()
    label_marks: Counter[Kind] = Counter()
    label_right: Counter[Kind] = Counter()
    found: Counter[Kind] = Counter()
    found_right: Counter[Kind] = Counter()
    confused: Counter[tuple[Kind, Kind]] = Counter()
    # the network's marks that are no labelled sign, by whether the labels paint their layer there
    strays: Counter[str] = Counter()
    strays_rejected: Counter[str] = Counter()
    for path in pages:
        page: LabelledPage = load_page(path=path)
        signs: list[Sign] = read_signs(path=path, page=page)
        signs_total.update(sign.kind for sign in signs)

        truth: NDArray[np.bool_] = (page.targets[: len(Layer)] >= 128) & page.known
        marks: list[Mark] = page_marks(page=page, layers=truth, heads=page.heads.astype(np.float64))
        matches: list[int | None] = match_signs(marks=marks, signs=signs)
        taken: set[int] = set()
        for match, offered in zip(
            matches,
            name_marks(classifier=networks.classifier, ink=page.ink, marks=marks),
            strict=True,
        ):
            if match is None or match in taken:
                continue
            taken.add(match)
            label_marks[signs[match].kind] += 1
            label_right[signs[match].kind] += offered[0][0] is signs[match].kind

        with Image.open(path.with_suffix(".png")) as picture:
            grey: NDArray[np.uint8] = np.array(picture.convert("L"))
        recognized: RecognizedPage = recognize_page(
            image=prepare_page(grey=grey), networks=networks
        )
        marks = list(recognized.marks)
        matches = match_signs(marks=marks, signs=signs)
        # a sign cut into several matching marks counts once, and is right if any of them is
        answers: dict[int, list[Kind]] = {}
        for mark, match, named in zip(
            marks, matches, [names[0][0] for names in recognized.names], strict=True
        ):
            if match is not None:
                answers.setdefault(match, []).append(named)
                continue
            window: tuple[slice, slice] = (
                slice(mark.top, mark.top + mark.height),
                slice(mark.left, mark.left + mark.width),
            )
            under: NDArray[np.bool_] = truth[list(Layer).index(mark.layer)][window] & mark.mask
            on_paint: float = int(under.sum()) / max(1, int(mark.mask.sum()))
            group: str = "on its own layer's paint" if on_paint >= 0.5 else "on other things"
            strays[group] += 1
            strays_rejected[group] += named is Kind.NONE
        for index, names in answers.items():
            kind: Kind = signs[index].kind
            found[kind] += 1
            if kind in names:
                found_right[kind] += 1
            else:
                confused[(kind, names[0])] += 1

    table: dict[str, dict[str, int]] = {
        kind.value: {
            "signs": signs_total[kind],
            "label_marks": label_marks[kind],
            "label_right": label_right[kind],
            "found": found[kind],
            "found_right": found_right[kind],
        }
        for kind in Kind
        if signs_total[kind]
    }
    print(f"{len(pages)} pages")
    print(f"  {'kind':14s} {'signs':>7s} {'on labels':>10s} {'found':>7s} {'found+right':>12s}")
    for name, row in table.items():
        on_labels: str = (
            f"{100 * row['label_right'] / row['label_marks']:9.1f}%"
            if row["label_marks"]
            else "        - "
        )
        print(
            f"  {name:14s} {row['signs']:7d} {on_labels} "
            f"{100 * row['found'] / row['signs']:6.1f}% "
            f"{100 * row['found_right'] / row['signs']:11.1f}%"
        )
    total: int = sum(signs_total.values())
    print(
        f"  {'all':14s} {total:7d} "
        f"{100 * sum(label_right.values()) / max(1, sum(label_marks.values())):9.1f}% "
        f"{100 * sum(found.values()) / total:6.1f}% "
        f"{100 * sum(found_right.values()) / total:11.1f}%"
    )
    for group, count in strays.items():
        print(f"  strays {group}: {count}, of them answered none {strays_rejected[group]}")
    worst: list[tuple[tuple[Kind, Kind], int]] = confused.most_common(12)
    for (kind, named), count in worst:
        print(f"  {kind.value} named {named.value}: {count}")
    if args.output:
        args.output.write_text(
            json.dumps(
                {
                    "pages": len(pages),
                    "kinds": table,
                    "strays": dict(strays),
                    "strays_rejected": dict(strays_rejected),
                    "confused": [
                        [kind.value, named.value, count]
                        for (kind, named), count in confused.most_common()
                    ],
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
