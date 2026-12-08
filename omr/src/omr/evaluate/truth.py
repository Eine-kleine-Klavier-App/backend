"""What the exported score says, to grade the reading against: the places of the measures of a
page and the notes and rests of a piece."""

import xml.etree.ElementTree as ET
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import pypdfium2 as pdfium  # type: ignore[import-untyped]
from PIL import Image

from omr.dataset.export.export_folder import MPOS_UNITS_PER_SVG_UNIT, export_of, svg_pages
from omr.dataset.labels.svg_page import SvgPage, read_svg_page
from omr.dataset.pages import LabelledPage

_TYPES: dict[str, Fraction] = {
    "breve": Fraction(8),
    "whole": Fraction(4),
    "half": Fraction(2),
    "quarter": Fraction(1),
    "eighth": Fraction(1, 2),
    "16th": Fraction(1, 4),
    "32nd": Fraction(1, 8),
    "64th": Fraction(1, 16),
    "128th": Fraction(1, 32),
}


@dataclass(frozen=True, slots=True)
class TrueNotes:
    """What the MusicXML says: for each note its written value and whether it is in a tuplet; the
    measures (by number, from 0) holding a tie's end or under an octave line; the rests of each
    measure as (staff, value), and the staves of each that rest the whole measure."""

    notes: dict[tuple[str, int, str, Fraction, tuple[str, str, str]], tuple[Fraction, bool]]
    tied: set[int]
    shifted: set[int]
    rests: list[Counter[tuple[int, Fraction]]]
    full_rests: list[set[int]]
    numbers: dict[str, int]


def true_measures(*, path: Path, page: LabelledPage) -> list[tuple[float, float, float]]:
    """(left, right, middle height) of each measure of the page, on the network's page. The export
    stretches a measure over what stands after its barline, such as a courtesy sign."""
    export: Path = export_of(labels=path.parent)
    number: int = int(path.stem.rpartition("-")[2]) - 1
    svg: SvgPage = read_svg_page(path=svg_pages(directory=export)[number])
    with Image.open(path.with_suffix(".png")) as image:
        width: int
        height: int
        width, height = image.size
    with closing(pdfium.PdfDocument(export / "score.pdf")) as pdf:
        points_wide: float
        points_high: float
        points_wide, points_high = pdf[number].get_size()
    x_scale: float = width / (points_wide / 72 * svg.units_per_inch) * page.scale[0]
    y_scale: float = height / (points_high / 72 * svg.units_per_inch) * page.scale[1]

    measures: list[tuple[float, float, float]] = []
    for position in ET.parse(export / "score.mpos").getroot().findall("elements/element"):
        if int(position.get("page", "-1")) != number:
            continue
        x: float
        y: float
        wide: float
        high: float
        x, y, wide, high = (
            float(position.get(key, "")) / MPOS_UNITS_PER_SVG_UNIT for key in ("x", "y", "sx", "sy")
        )
        measures.append(
            (
                (x - svg.view_box.left) * x_scale,
                (x + wide - svg.view_box.left) * x_scale,
                (y + high / 2 - svg.view_box.top) * y_scale,
            )
        )
    return measures


def true_notes(*, export: Path) -> TrueNotes:
    """What the MusicXML of the export in ``export`` says of its notes and rests."""
    truth: TrueNotes = TrueNotes(
        notes={}, tied=set(), shifted=set(), rests=[], full_rests=[], numbers={}
    )
    score: ET.Element = ET.parse(export / "score.musicxml").getroot()
    divisions: int = 1
    # the staves an octave line is running over
    shifted: set[str] = set()
    for index, measure in enumerate(score.findall("part/measure")):
        number: str = measure.get("number", str(index + 1))
        truth.numbers[number] = index
        truth.rests.append(Counter())
        truth.full_rests.append(set())
        divisions = int(measure.findtext("attributes/divisions", str(divisions)))
        cursor: Fraction = Fraction()
        onset: Fraction = Fraction()
        if shifted:
            truth.shifted.add(index)
        for element in measure:
            if element.tag == "direction":
                for shift in element.findall("direction-type/octave-shift"):
                    line_staff: str = element.findtext("staff", "1")
                    if shift.get("type") == "stop":
                        shifted.discard(line_staff)
                    else:
                        shifted.add(line_staff)
                    truth.shifted.add(index)
                continue
            if element.tag not in ("note", "backup", "forward"):
                continue
            duration: Fraction = Fraction(int(element.findtext("duration", "0")), divisions)
            if element.tag != "note":
                cursor += duration if element.tag == "forward" else -duration
                continue
            if element.find("grace") is not None:
                continue
            if element.find("chord") is None:
                onset = cursor
                cursor += duration
            if any(tie.get("type") == "stop" for tie in element.findall("tie")):
                truth.tied.add(index)
            staff: int = int(element.findtext("staff", "1"))
            written: str | None = element.findtext("type")
            value: Fraction | None = (
                _TYPES[written] * (2 - Fraction(1, 2 ** len(element.findall("dot"))))
                if written is not None
                else None
            )
            rest: ET.Element | None = element.find("rest")
            pitch: ET.Element | None = element.find("pitch")
            if rest is not None:
                if element.get("print-object") == "no":
                    continue
                if rest.get("measure") == "yes" or value is None:
                    truth.full_rests[index].add(staff - 1)
                else:
                    truth.rests[index][(staff - 1, value)] += 1
            elif pitch is not None and value is not None:
                key = (
                    number,
                    staff,
                    element.findtext("voice", "1"),
                    onset,
                    (
                        pitch.findtext("step", ""),
                        pitch.findtext("alter", "0"),
                        pitch.findtext("octave", ""),
                    ),
                )
                truth.notes[key] = (value, element.find("time-modification") is not None)
    return truth
