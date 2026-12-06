"""Build PDF page images and symbol annotations from MuseScore exports."""

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass, field
from math import ceil, floor, isfinite
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium  # type: ignore[import-untyped]
from numpy.typing import NDArray

from omr.dataset.export.export_folder import MPOS_UNITS_PER_SVG_UNIT, svg_pages, verify_export
from omr.dataset.labels.formats import (
    AnnotatedPage,
    AnnotationIssue,
    IssueReason,
    NoteLabel,
    RestLabel,
    ScoreAnnotations,
    SignLabel,
    SymbolLabel,
)
from omr.dataset.labels.glyphs import GLYPH_KINDS, Glyph, read_glyphs
from omr.dataset.labels.masks import write_masks
from omr.dataset.labels.score_notes import ScoreNote, read_chords, read_rests
from omr.dataset.labels.svg_page import Box, Point, SvgPage, SymbolClass, read_svg_page
from omr.dataset.staged_directory import staged_directory
from omr.read.kinds import DIGITS, LAYER_KINDS, Kind
from omr.read.layers import Layer
from omr.read.page import DPI

_STEM_DIRECTIONS: tuple[str, str] = ("up", "down")
# how far a glyph's centre may lie from the centre of the shape that draws it, in page pixels
_GLYPH_TOLERANCE: float = 3.0
_HOLLOW_HEADS: dict[str, Kind] = {"whole": Kind.HEAD_WHOLE, "half": Kind.HEAD_HALF}

# how far a symbol may lie from where the MusicXML puts it, in MusicXML layout units
_HEAD_TOLERANCE: float = 3.0
_STEM_END_TOLERANCE: float = 3.0
_STEM_SIDE_TOLERANCE: float = 2.5
_REST_TOLERANCE: float = 2.0


@dataclass(frozen=True, slots=True)
class RestNotation:
    written_type: str | None
    is_measure_rest: bool


@dataclass(slots=True)
class PageLabels:
    """What the score says about one page's symbols."""

    notes: list[NoteLabel] = field(default_factory=list)
    rests: list[RestLabel] = field(default_factory=list)
    # by the rest symbol's id; two voices may share one drawn rest
    rest_notation: dict[int, set[RestNotation]] = field(default_factory=dict)
    # by the head symbol's id; notes of two voices may share one drawn head
    head_kinds: dict[int, set[Kind]] = field(default_factory=dict)
    # by the box of a time signature's glyph
    time_kinds: dict[Box, Kind] = field(default_factory=dict)


def _pixel_box(
    *, box: Box, canvas: Box, x_scale: float, y_scale: float, width: int, height: int
) -> list[int]:
    left: int = max(0, floor((box.left - canvas.left) * x_scale))
    top: int = max(0, floor((box.top - canvas.top) * y_scale))
    right: int = min(width, ceil((box.right - canvas.left) * x_scale))
    bottom: int = min(height, ceil((box.bottom - canvas.top) * y_scale))
    if left >= right or top >= bottom:
        raise ValueError("An SVG symbol falls outside the page.")
    return [left, top, right, bottom]


def _label_time_signatures(
    *,
    measures: Sequence[ET.Element],
    positions: Sequence[ET.Element],
    pages: Sequence[SvgPage],
    page_labels: Sequence[PageLabels],
) -> None:
    """Give each time signature glyph its digit, taken from the score's own time signature.

    A signature is left unlabelled when its glyphs do not add up to the digits of the score.
    """
    # by measure index, the digits of the upper and of the lower row
    written: dict[int, tuple[list[Kind], list[Kind]]] = {}
    for index, measure in enumerate(measures):
        time: ET.Element | None = measure.find("attributes/time")
        if time is None or time.get("print-object") == "no":
            continue
        symbol: str | None = time.get("symbol")
        beats: str = time.findtext("beats", "")
        beat_type: str = time.findtext("beat-type", "")
        if symbol in ("common", "cut"):
            written[index] = ([Kind.TIME_COMMON if symbol == "common" else Kind.TIME_CUT], [])
        elif beats.isdigit() and beat_type.isdigit():
            written[index] = (
                [DIGITS[int(digit)] for digit in beats],
                [DIGITS[int(digit)] for digit in beat_type],
            )

    # the glyphs of one drawn signature: by page, measure it stands in, measure it belongs to
    # and staff
    stacks: dict[tuple[int, int, int, int], list[Box]] = {}
    for index, position in enumerate(positions):
        page_index: int = int(position.get("page", "-1"))
        left: float = float(position.get("x", "")) / MPOS_UNITS_PER_SVG_UNIT
        top: float = float(position.get("y", "")) / MPOS_UNITS_PER_SVG_UNIT
        width: float = float(position.get("sx", "")) / MPOS_UNITS_PER_SVG_UNIT
        height: float = float(position.get("sy", "")) / MPOS_UNITS_PER_SVG_UNIT
        for layer, box in pages[page_index].signs:
            x: float = (box.left + box.right) / 2
            if layer is not Layer.TIME_SIGNATURE or not (
                left <= x < left + width and top <= box.center_y <= top + height
            ):
                continue
            # at the end of a system a signature warns of the next measure's; where both
            # measures have one, its side of this measure tells which it is
            warns: bool = index + 1 in written and (index not in written or x > left + width / 2)
            owner: int = index + 1 if warns else index
            staff: int = 0 if box.center_y < top + height / 2 else 1
            stacks.setdefault((page_index, index, owner, staff), []).append(box)

    for (page_index, _, owner, _), boxes in stacks.items():
        if owner not in written:
            continue
        upper: list[Kind]
        lower: list[Kind]
        upper, lower = written[owner]
        middle: float = (min(box.top for box in boxes) + max(box.bottom for box in boxes)) / 2
        rows: list[list[Box]] = [list(boxes), []]
        if lower:
            rows = [
                [box for box in boxes if box.center_y < middle],
                [box for box in boxes if box.center_y >= middle],
            ]
        if [len(row) for row in rows] != [len(upper), len(lower)]:
            continue
        for row, kinds in zip(rows, (upper, lower), strict=True):
            for box, kind in zip(sorted(row, key=lambda item: item.left), kinds, strict=True):
                page_labels[page_index].time_kinds[box] = kind


def _find_heads(
    *, page: SvgPage, note: ScoreNote, measure_origin: Point, scale: float
) -> list[Box]:
    if note.layout_position is None:
        return []
    x: float = measure_origin[0] + note.layout_position[0] * scale
    y: float = measure_origin[1] - note.layout_position[1] * scale
    tolerance: float = _HEAD_TOLERANCE * scale
    return [
        head
        for head in page.symbols[SymbolClass.NOTEHEAD]
        if abs(head.left - x) <= tolerance and abs(head.center_y - y) <= tolerance
    ]


def _find_stems(*, page: SvgPage, heads: Sequence[Box], direction: str, scale: float) -> list[int]:
    goes_up: bool = direction == "up"
    head_ys: list[float] = [head.center_y for head in heads]
    # a stem starts at the chord's far end from where it points
    anchor: float = max(head_ys) if goes_up else min(head_ys)
    candidates: list[int] = []
    for stem, symbol_id in page.symbols[SymbolClass.STEM].items():
        base: float = stem.bottom if goes_up else stem.top
        if abs(base - anchor) > _STEM_END_TOLERANCE * scale:
            continue
        x: float = (stem.left + stem.right) / 2
        if any(
            min(abs(x - head.left), abs(x - head.right)) <= _STEM_SIDE_TOLERANCE * scale
            for head in heads
        ):
            candidates.append(symbol_id)
    return candidates


def label_chord(
    *,
    chord: Sequence[ScoreNote],
    page: SvgPage,
    labels: PageLabels,
    measure: str,
    measure_origin: Point,
    scale: float,
    issues: list[AnnotationIssue],
) -> None:
    heads: list[list[Box]] = [
        _find_heads(page=page, note=note, measure_origin=measure_origin, scale=scale)
        for note in chord
    ]
    stem_candidates: dict[str, list[int]] = {}
    for direction in _STEM_DIRECTIONS:
        chord_heads: list[Box] = [
            matches[0]
            for note, matches in zip(chord, heads, strict=True)
            if note.stem == direction and len(matches) == 1
        ]
        if chord_heads:
            stem_candidates[direction] = _find_stems(
                page=page, heads=chord_heads, direction=direction, scale=scale
            )

    for note, matches in zip(chord, heads, strict=True):
        label: NoteLabel = {
            "measure": measure,
            "voice": note.voice,
            "staff": note.staff,
            "onset": str(note.onset),
            "duration": str(note.duration),
            "pitch": note.pitch,
            "head_id": (
                page.symbols[SymbolClass.NOTEHEAD][matches[0]] if len(matches) == 1 else None
            ),
            "stem_id": None,
        }
        reason: IssueReason | None = None
        if len(matches) != 1:
            reason = IssueReason.AMBIGUOUS_NOTEHEAD if matches else IssueReason.MISSING_NOTEHEAD
        elif note.stem in _STEM_DIRECTIONS:
            stems: list[int] = stem_candidates[note.stem]
            if len(stems) == 1:
                label["stem_id"] = stems[0]
            else:
                reason = IssueReason.AMBIGUOUS_STEM if stems else IssueReason.MISSING_STEM
        elif note.stem not in (None, "none"):
            reason = IssueReason.UNSUPPORTED_STEM
        if reason is not None:
            issues.append({**label, "reason": reason})
        if label["head_id"] is not None and note.written_type is not None:
            # a grace note is the only note the file gives no time to
            labels.head_kinds.setdefault(label["head_id"], set()).add(
                Kind.HEAD_GRACE
                if note.duration == 0
                else _HOLLOW_HEADS.get(note.written_type, Kind.HEAD_BLACK)
            )
        labels.notes.append(label)


def label_rests(
    *,
    measure: ET.Element,
    divisions: int,
    measure_number: str,
    page: SvgPage,
    labels: PageLabels,
    measure_origin: Point,
    scale: float,
    issues: list[AnnotationIssue],
) -> None:
    rests: dict[Box, int] = page.symbols.get(SymbolClass.REST, {})
    tolerance: float = _REST_TOLERANCE * scale
    for rest in read_rests(measure=measure, divisions=divisions):
        label: RestLabel = {
            "measure": measure_number,
            "voice": rest.voice,
            "staff": rest.staff,
            "onset": str(rest.onset),
            "duration": str(rest.duration),
            "rest_id": None,
            "printed": rest.printed,
        }
        labels.rests.append(label)
        if not rest.printed:
            continue
        matches: list[int] = []
        if rest.layout_position is not None:
            x: float = measure_origin[0] + rest.layout_position[0] * scale
            y: float = measure_origin[1] - rest.layout_position[1] * scale
            matches = [
                symbol_id
                for box, symbol_id in rests.items()
                if box.left - tolerance <= x <= box.right + tolerance
                and box.top - tolerance <= y <= box.bottom + tolerance
            ]
        reason: IssueReason
        if len(matches) == 1:
            label["rest_id"] = matches[0]
            notation: set[RestNotation] = labels.rest_notation.setdefault(matches[0], set())
            notation.add(
                RestNotation(written_type=rest.written_type, is_measure_rest=rest.is_measure_rest)
            )
            if len(notation) == 1:
                continue
            reason = IssueReason.CONFLICTING_REST_TYPES
        else:
            reason = IssueReason.AMBIGUOUS_REST if matches else IssueReason.MISSING_REST
        issues.append(
            {
                "measure": measure_number,
                "voice": rest.voice,
                "staff": rest.staff,
                "reason": reason,
            }
        )


def _label_score(
    *, score_dir: Path, pages: Sequence[SvgPage]
) -> tuple[list[PageLabels], list[AnnotationIssue]]:
    score: ET.Element = ET.parse(score_dir / "score.musicxml").getroot()
    page_width: float = float(score.findtext("defaults/page-layout/page-width", "0"))
    if not isfinite(page_width) or page_width <= 0:
        raise ValueError("The MusicXML has no usable page width.")
    positions: list[ET.Element] = (
        ET.parse(score_dir / "score.mpos").getroot().findall("elements/element")
    )
    measures: list[ET.Element] = score.findall("part/measure")
    page_labels: list[PageLabels] = [PageLabels() for _ in pages]
    issues: list[AnnotationIssue] = []
    divisions: int = 1
    for index, (measure, position) in enumerate(zip(measures, positions, strict=True), start=1):
        divisions = int(measure.findtext("attributes/divisions", str(divisions)))
        if divisions <= 0:
            raise ValueError(f"Measure {index} has invalid divisions.")
        page_index: int = int(position.get("page", "-1"))
        page: SvgPage = pages[page_index]
        x: float = float(position.get("x", "")) / MPOS_UNITS_PER_SVG_UNIT
        y: float = float(position.get("y", "")) / MPOS_UNITS_PER_SVG_UNIT
        measure_number: str = measure.get("number", str(index))
        scale: float = page.view_box.width / page_width
        for chord in read_chords(measure=measure, divisions=divisions):
            label_chord(
                chord=chord,
                page=page,
                labels=page_labels[page_index],
                measure=measure_number,
                measure_origin=(x, y),
                scale=scale,
                issues=issues,
            )
        label_rests(
            measure=measure,
            divisions=divisions,
            measure_number=measure_number,
            page=page,
            labels=page_labels[page_index],
            measure_origin=(x, y),
            scale=scale,
            issues=issues,
        )
    _label_time_signatures(
        measures=measures, positions=positions, pages=pages, page_labels=page_labels
    )
    return page_labels, issues


def _write_score_annotations(*, score_dir: Path, output_dir: Path) -> None:
    verify_export(directory=score_dir)
    pages: list[SvgPage] = [read_svg_page(path=path) for path in svg_pages(directory=score_dir)]
    page_labels: list[PageLabels]
    issues: list[AnnotationIssue]
    page_labels, issues = _label_score(score_dir=score_dir, pages=pages)

    rendered_pages: list[AnnotatedPage] = []
    with pdfium.PdfDocument(score_dir / "score.pdf") as pdf:
        if len(pdf) != len(pages):
            raise ValueError("The PDF and the SVG have different page counts.")
        for index, (page, labels) in enumerate(zip(pages, page_labels, strict=True)):
            image_name: str = f"page-{index + 1}.png"
            width: int
            height: int
            page_width_points: float
            page_height_points: float
            grey: NDArray[np.uint8]
            with (
                closing(pdf[index]) as pdf_page,
                closing(pdf_page.render(scale=DPI / 72)) as bitmap,
                bitmap.to_pil() as image,
            ):
                width, height = image.size
                page_width_points, page_height_points = pdf_page.get_size()
                image.save(output_dir / image_name)
                grey = np.array(image.convert("L"))
                glyphs: list[Glyph] = read_glyphs(
                    pdf_page=pdf_page,
                    x_scale=width / page_width_points,
                    y_scale=height / page_height_points,
                )

            # the PDF draws the SVG's units at their true size, but its page size is rounded to
            # whole points and the bitmap of that page to whole pixels, which stretches the drawing
            canvas: Box = page.view_box
            x_scale: float = width / (page_width_points / 72 * page.units_per_inch)
            y_scale: float = height / (page_height_points / 72 * page.units_per_inch)
            write_masks(
                path=output_dir / f"page-{index + 1}.npz",
                page=page,
                image=grey,
                x_scale=x_scale,
                y_scale=y_scale,
            )
            symbols: list[SymbolLabel] = []
            for kind, boxes in page.symbols.items():
                for box, symbol_id in boxes.items():
                    symbol: SymbolLabel = {
                        "id": symbol_id,
                        "class": kind,
                        "bbox": _pixel_box(
                            box=box,
                            canvas=canvas,
                            x_scale=x_scale,
                            y_scale=y_scale,
                            width=width,
                            height=height,
                        ),
                    }
                    notation: set[RestNotation] = labels.rest_notation.get(symbol_id, set())
                    if kind is SymbolClass.REST and len(notation) == 1:
                        rest: RestNotation = next(iter(notation))
                        symbol["rest_type"] = rest.written_type
                        symbol["is_measure_rest"] = rest.is_measure_rest
                    symbols.append(symbol)

            signs: list[SignLabel] = []
            for box, symbol_id in page.symbols[SymbolClass.NOTEHEAD].items():
                head_kinds: set[Kind] = labels.head_kinds.get(symbol_id, set())
                if len(head_kinds) == 1:
                    signs.append(
                        {
                            "layer": Layer.NOTEHEAD,
                            "kind": next(iter(head_kinds)),
                            "bbox": _pixel_box(
                                box=box,
                                canvas=canvas,
                                x_scale=x_scale,
                                y_scale=y_scale,
                                width=width,
                                height=height,
                            ),
                        }
                    )
            for layer, box in page.signs:
                # MuseScore may draw a sign off the paper (a pedal release past its right edge):
                # one that leaves no pixel on the page is not labelled
                bbox: list[int]
                try:
                    bbox = _pixel_box(
                        box=box,
                        canvas=canvas,
                        x_scale=x_scale,
                        y_scale=y_scale,
                        width=width,
                        height=height,
                    )
                except ValueError:
                    continue
                sign_kind: Kind | None = labels.time_kinds.get(box)
                if layer is Layer.TUPLET:
                    sign_kind = page.tuplet_digits.get(box)
                elif layer is Layer.FINGERING:
                    sign_kind = page.fingering_digits.get(box)
                elif box in page.slashes:
                    sign_kind = Kind.GRACE_SLASH
                elif layer is not Layer.TIME_SIGNATURE:
                    # exactly one character may sit on the shape, or its kind is unknown
                    centre_x: float = ((box.left + box.right) / 2 - canvas.left) * x_scale
                    centre_y: float = (box.center_y - canvas.top) * y_scale
                    codes: list[int] = [
                        glyph.code
                        for glyph in glyphs
                        if abs(glyph.x - centre_x) <= _GLYPH_TOLERANCE
                        and abs(glyph.y - centre_y) <= _GLYPH_TOLERANCE
                    ]
                    sign_kind = GLYPH_KINDS.get(codes[0]) if len(set(codes)) == 1 else None
                if sign_kind in LAYER_KINDS[layer]:
                    signs.append({"layer": layer, "kind": sign_kind, "bbox": bbox})
            rendered_pages.append(
                {
                    "image": image_name,
                    "width": width,
                    "height": height,
                    "symbols": symbols,
                    "notes": labels.notes,
                    "rests": labels.rests,
                    "signs": signs,
                }
            )

    annotations: ScoreAnnotations = {"dpi": DPI, "pages": rendered_pages, "issues": issues}
    (output_dir / "annotations.json").write_text(
        json.dumps(annotations, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def build_annotations(*, source_dir: Path, output_dir: Path) -> int:
    """Write a whole set of annotations and page images to a new directory."""
    scores: list[Path] = sorted(path for path in source_dir.resolve().iterdir() if path.is_dir())
    if not scores:
        raise ValueError(f"No exported scores were found in {source_dir}.")

    with staged_directory(output_dir=output_dir) as batch:
        for score_dir in scores:
            destination: Path = batch / score_dir.name
            destination.mkdir(parents=True)
            try:
                _write_score_annotations(score_dir=score_dir, output_dir=destination)
            except (ET.ParseError, OSError, ValueError) as error:
                raise ValueError(f"{score_dir.name}: {error}") from error
    return len(scores)


def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_dir", type=Path, help="folder produced by export_score")
    parser.add_argument(
        "output_dir", type=Path, help="new folder for the page images and annotations"
    )
    args: argparse.Namespace = parser.parse_args()
    try:
        count: int = build_annotations(source_dir=args.source_dir, output_dir=args.output_dir)
    except (OSError, ValueError) as error:
        print(f"Annotation failed: {error}", file=sys.stderr)
        return 1
    print(f"Annotated {count} scores in {args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
