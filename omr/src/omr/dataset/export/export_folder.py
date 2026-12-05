"""The folder of one exported score: its PDF, SVG pages, MusicXML and measure positions."""

import os
import xml.etree.ElementTree as ET
from math import isfinite
from pathlib import Path

_SVG_TAG: str = "{http://www.w3.org/2000/svg}svg"
# MuseScore 4.7's measure-position export uses 12 units per SVG viewBox unit.
MPOS_UNITS_PER_SVG_UNIT: float = 12.0


def export_of(*, labels: Path) -> Path:
    """The export of the piece whose labels lie in ``labels``: the labels of
    ``<data>/<annotations>/<font>/<piece>/`` are made from ``<data>/exports/<font>/<piece>/``."""
    return labels.parents[2] / "exports" / labels.parent.name / labels.name


def svg_pages(*, directory: Path) -> list[Path]:
    """The SVG pages in order: ``score.svg``, or ``score-1.svg`` onwards."""
    single_page: Path = directory / "score.svg"
    numbered_pages: set[Path] = set(directory.glob("score-*.svg"))
    if single_page.is_file() and not numbered_pages:
        return [single_page]

    pages: list[Path] = [
        directory / f"score-{number}.svg" for number in range(1, len(numbered_pages) + 1)
    ]
    if single_page.exists() or not pages or numbered_pages != set(pages):
        raise ValueError("The SVG pages are missing, or their numbering is incomplete.")
    return pages


def verify_export(*, directory: Path) -> None:
    """Refuse a folder that is not a complete export of a two-staff solo part."""
    pdf_path: Path = directory / "score.pdf"
    with pdf_path.open("rb") as pdf:
        if not pdf.read(5).startswith(b"%PDF-"):
            raise ValueError(f"{pdf_path.name} has no PDF header.")
        size: int = pdf.seek(0, os.SEEK_END)
        pdf.seek(max(0, size - 1024))
        if not pdf.read().rstrip().endswith(b"%%EOF"):
            raise ValueError(f"{pdf_path.name} has no end marker.")

    pages: list[Path] = svg_pages(directory=directory)
    for path in pages:
        svg: ET.Element = ET.parse(path).getroot()
        if svg.tag != _SVG_TAG or not svg.get("viewBox") or len(svg) == 0:
            raise ValueError(f"{path.name} is not a complete SVG page.")

    score: ET.Element = ET.parse(directory / "score.musicxml").getroot()
    parts: list[ET.Element] = score.findall("part")
    if score.tag != "score-partwise" or len(parts) != 1:
        raise ValueError("A partwise MusicXML score with one part is expected.")
    measures: list[ET.Element] = parts[0].findall("measure")
    if {staves.text for staves in parts[0].findall("measure/attributes/staves")} != {"2"}:
        raise ValueError("A part with two staves is expected.")

    positions: list[ET.Element] = (
        ET.parse(directory / "score.mpos").getroot().findall("elements/element")
    )
    if not measures or len(positions) != len(measures):
        raise ValueError("The number of measure positions differs from the MusicXML.")
    for index, position in enumerate(positions):
        if position.get("id") != str(index):
            raise ValueError("The measure positions are out of order.")
        page: int = int(position.get("page", "-1"))
        if not 0 <= page < len(pages):
            raise ValueError(f"Measure {index + 1} refers to a missing SVG page.")
        has_finite_coordinates: bool
        try:
            has_finite_coordinates = all(
                isfinite(float(position.get(key, ""))) for key in ("x", "y", "sx", "sy")
            )
        except ValueError:
            has_finite_coordinates = False
        if not has_finite_coordinates:
            raise ValueError(f"Measure {index + 1} has invalid coordinates.")
