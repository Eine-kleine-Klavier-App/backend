"""Compare the clefs, keys and time signatures read from whole pieces with their MusicXML: from
the labels, or from what the two networks give."""

import argparse
import json
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from omr.dataset.export.export_folder import export_of
from omr.dataset.pages import LabelledPage, load_page
from omr.evaluate.pieces import add_page_flags, page_symbols, pages_and_networks, pages_by_piece
from omr.evaluate.truth import true_measures
from omr.read.kinds import Kind
from omr.read.networks import Networks
from omr.read.rules.attributes import Attributes, PageMeasures, read_attributes
from omr.read.rules.links import Links, link_page
from omr.read.rules.measures import find_measures
from omr.read.staves import Staff

_CLEF_SIGNS: dict[str, Kind] = {"G": Kind.CLEF_G, "F": Kind.CLEF_F, "C": Kind.CLEF_C}
_FIELDS: tuple[str, ...] = (
    "time",
    "key",
    "upper clef",
    "lower clef",
    "clef changes",
    "place of a change",
)


@dataclass(frozen=True, slots=True)
class _Truth:
    """A measure of the MusicXML: its time and key, the clefs it starts with as (sign, line), and
    for each change inside it the staff, the new clef and how many notes and rests of the staff
    start before it."""

    time: tuple[int, int] | None
    fifths: int
    clefs: tuple[tuple[Kind, int], tuple[Kind, int]]
    changes: tuple[tuple[int, tuple[Kind, int], int], ...]


def _true_attributes(*, export: Path) -> list[_Truth]:
    time: tuple[int, int] | None = None
    fifths: int = 0
    clefs: list[tuple[Kind, int]] = [(Kind.CLEF_G, 2), (Kind.CLEF_F, 4)]
    result: list[_Truth] = []
    score: ET.Element = ET.parse(export / "score.musicxml").getroot()
    for measure in score.findall("part/measure"):
        cursor: int = 0
        onset: int = 0
        start: list[tuple[Kind, int]] | None = None
        changed: list[tuple[int, tuple[Kind, int], int]] = []
        # (staff, onset, what is drawn) of each printed note and rest: two voices on one pitch
        # share a head
        printed: set[tuple[int, int, str]] = set()
        for element in measure:
            if element.tag in ("note", "forward"):
                if start is None:
                    start = list(clefs)
                duration: int = int(element.findtext("duration", "0"))
                if element.find("chord") is None:
                    onset = cursor
                    if element.find("grace") is None:
                        cursor += duration
                if element.tag == "note" and element.get("print-object") != "no":
                    drawn: str = (
                        "rest " + element.findtext("voice", "1")
                        if element.find("pitch") is None
                        else element.findtext("pitch/step", "")
                        + element.findtext("pitch/octave", "")
                    )
                    printed.add((int(element.findtext("staff", "1")) - 1, onset, drawn))
            elif element.tag == "backup":
                cursor -= int(element.findtext("duration", "0"))
            elif element.tag == "attributes":
                # a hidden time signature is not on the page: the last printed one stays
                signature: ET.Element | None = element.find("time")
                if signature is not None and signature.get("print-object") != "no":
                    time = (
                        int(element.findtext("time/beats", "4")),
                        int(element.findtext("time/beat-type", "4")),
                    )
                if element.find("key") is not None:
                    fifths = int(element.findtext("key/fifths", "0"))
                for clef in element.findall("clef"):
                    staff: int = int(clef.get("number", "1")) - 1
                    clefs[staff] = (
                        _CLEF_SIGNS[clef.findtext("sign", "G")],
                        int(clef.findtext("line", "2")),
                    )
                    if cursor > 0:
                        changed.append((staff, clefs[staff], cursor))
                    elif start is not None:
                        start[staff] = clefs[staff]
        at_start: list[tuple[Kind, int]] = start or clefs
        result.append(
            _Truth(
                time=time,
                fifths=fifths,
                clefs=(at_start[0], at_start[1]),
                changes=tuple(
                    (staff, clef, sum(1 for s, o, _ in printed if s == staff and o < at))
                    for staff, clef, at in changed
                ),
            )
        )
    return result


def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    add_page_flags(parser=parser)
    args: argparse.Namespace = parser.parse_args()
    pages: list[Path]
    networks: Networks | None
    pages, networks = pages_and_networks(parser=parser, args=args)

    # a piece is read as a whole, its pages in order
    pieces: dict[Path, list[Path]] = pages_by_piece(paths=pages)

    wrong: Counter[str] = Counter()
    compared: Counter[str] = Counter()
    left_out: int = 0
    total: int = 0
    examples: list[str] = []
    for folder, paths in pieces.items():
        export: Path = export_of(labels=folder)
        truth: list[_Truth] = _true_attributes(export=export)
        given: list[PageMeasures] = []
        places: list[list[tuple[float, float, float]]] = []
        # the measures of the MusicXML that stand before each page
        before: list[int] = []
        for path in paths:
            labelled: LabelledPage = load_page(path=path)
            links: Links = link_page(
                symbols=page_symbols(path=path, page=labelled, networks=networks, cache=args.cache)
            )
            before.append(sum(len(items) for items in places))
            given.append(PageMeasures(measures=find_measures(links=links), links=links))
            places.append(true_measures(path=path, page=labelled))

        read: list[Attributes] = read_attributes(pages=given)
        index: int = 0
        for number, page in enumerate(given):
            taken: set[int] = set()
            # true measure of the page -> found measure of the page
            found: dict[int, int] = {}
            for position, (left, right, middle) in enumerate(places[number]):
                for own, measure in enumerate(page.measures):
                    if (
                        own not in taken
                        and measure.system.upper.lines[0]
                        <= middle
                        <= measure.system.lower.lines[-1]
                        and left < (measure.left + measure.right) / 2 < right
                    ):
                        taken.add(own)
                        found[position] = own
                        break

            total += len(places[number])
            left_out += len(places[number]) - len(found)
            for position, own in found.items():
                expected: _Truth = truth[before[number] + position]
                got: Attributes = read[index + own]
                measure = page.measures[own]
                # how many notes and rests of its staff stand left of each change
                placed: list[int] = []
                for change in got.clef_changes:
                    staff: Staff = (measure.system.upper, measure.system.lower)[change.staff]
                    stood: list[tuple[float, int]] = [
                        (head.x, head.staff) for head in page.links.heads
                    ] + [(rest.x, rest.staff) for rest in page.links.rests]
                    on_staff: int = len(
                        [
                            x
                            for x, drawn in stood
                            if measure.left < x < change.x and page.links.staves[drawn] == staff
                        ]
                    )
                    placed.append(on_staff)
                ordered: list[tuple[int, tuple[Kind, int], int]] = sorted(
                    expected.changes, key=lambda item: (item[0], item[2])
                )
                own_changes: list[tuple[int, tuple[Kind, int], int]] = sorted(
                    (
                        (change.staff, (change.clef.kind, change.clef.line), count)
                        for change, count in zip(got.clef_changes, placed, strict=True)
                    ),
                    key=lambda item: (item[0], item[2]),
                )
                right_of: dict[str, bool] = {
                    "time": got.time == expected.time,
                    "key": got.fifths == expected.fifths,
                    "upper clef": (got.clefs[0].kind, got.clefs[0].line) == expected.clefs[0],
                    "lower clef": (got.clefs[1].kind, got.clefs[1].line) == expected.clefs[1],
                    "clef changes": [c[:2] for c in own_changes] == [c[:2] for c in ordered],
                }
                if expected.changes and right_of["clef changes"]:
                    right_of["place of a change"] = own_changes == ordered
                for field, good in right_of.items():
                    compared[field] += 1
                    if not good:
                        wrong[field] += 1
                        examples.append(
                            f"{folder.parent.name}/{folder.name} "
                            f"measure {before[number] + position + 1}: {field}"
                        )
            index += len(page.measures)

    print(f"{len(pieces)} pieces, {total} measures, not compared (not found) {left_out}")
    for field in _FIELDS:
        print(f"  {field:18s} wrong {wrong[field]:5d} of {compared[field]}")
    for example in examples[:8]:
        print(f"  wrong: {example}")
    if args.output:
        args.output.write_text(
            json.dumps(
                {
                    "measures": total,
                    "not_compared": left_out,
                    "wrong": dict(wrong),
                    "compared": dict(compared),
                    "examples": examples,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
