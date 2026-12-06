"""Symbol boxes and drawn shapes of one SVG page exported by MuseScore."""

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise
from math import hypot, isclose, sqrt
from pathlib import Path

from omr.dataset.labels.outline_digits import FINGERING_DIGITS, digit_of, outline_key
from omr.read.kinds import LAYER_KINDS, Kind
from omr.read.layers import Layer


class SymbolClass(StrEnum):
    """A kind of symbol the labels of a page name."""

    CLEF = "clef"
    DOT = "dot"
    FLAG = "flag"
    NOTEHEAD = "notehead"
    REST = "rest"
    STEM = "stem"


# the class MuseScore writes on an SVG element, and its layer; a class not listed is OTHER
SVG_LAYERS: dict[str, Layer] = {
    "Note": Layer.NOTEHEAD,
    "Stem": Layer.STEM,
    "Beam": Layer.BEAM,
    "StaffLines": Layer.STAFF_LINE,
    "LedgerLine": Layer.LEDGER_LINE,
    "BarLine": Layer.BARLINE,
    "Accidental": Layer.ACCIDENTAL,
    "KeySig": Layer.KEY_SIGNATURE,
    "Clef": Layer.CLEF,
    "TimeSig": Layer.TIME_SIGNATURE,
    "Rest": Layer.REST,
    "NoteDot": Layer.DOT,
    "Hook": Layer.FLAG,
    "TieSegment": Layer.TIE_SLUR,
    "SlurSegment": Layer.TIE_SLUR,
    "Tuplet": Layer.TUPLET,
    "OttavaSegment": Layer.OCTAVE_LINE,
    "Articulation": Layer.ARTICULATION,
    "Fermata": Layer.ARTICULATION,
    "Ornament": Layer.ARTICULATION,
    "TrillSegment": Layer.ARTICULATION,
    "TremoloSingleChord": Layer.ARTICULATION,
    "StemSlash": Layer.ARTICULATION,
    "Dynamic": Layer.DYNAMIC,
    "HairpinSegment": Layer.HAIRPIN,
    "PedalSegment": Layer.PEDAL,
    "Arpeggio": Layer.ARPEGGIO,
    "VoltaSegment": Layer.VOLTA,
    "Fingering": Layer.FINGERING,
}

# the class MuseScore writes on an SVG element, and the symbol it draws
SVG_CLASSES: dict[str, SymbolClass] = {
    "Clef": SymbolClass.CLEF,
    "NoteDot": SymbolClass.DOT,
    "Hook": SymbolClass.FLAG,
    "Note": SymbolClass.NOTEHEAD,
    "Rest": SymbolClass.REST,
    "Stem": SymbolClass.STEM,
}


_NUMBER: re.Pattern[str] = re.compile(r"[-+]?(?:\d*\.\d+|\d+\.?\d*)(?:[eE][-+]?\d+)?")
_PATH_COMMAND: re.Pattern[str] = re.compile(r"([MLCZ])")
# straight pieces a curve is drawn with; a glyph's curves span a few pixels each
_CURVE_STEPS: int = 12

type Point = tuple[float, float]


@dataclass(frozen=True, slots=True)
class Box:
    left: float
    top: float
    right: float
    bottom: float

    @property
    def center_y(self) -> float:
        return (self.top + self.bottom) / 2

    @property
    def width(self) -> float:
        return self.right - self.left

    @property
    def height(self) -> float:
        return self.bottom - self.top


@dataclass(frozen=True, slots=True)
class _Subpath:
    """One pen stroke of a path: each segment is its end point, or a cubic's three points."""

    start: Point
    segments: list[tuple[Point, ...]]


@dataclass(frozen=True, slots=True)
class Shape:
    """One filled area of the page and the layer it belongs to.

    ``even_odd`` is the SVG fill rule; without it a hole is a contour that turns the other way.
    """

    layer: Layer
    contours: list[list[Point]]
    even_odd: bool


@dataclass(frozen=True, slots=True)
class SvgPage:
    """The page's drawing area, its shapes and, per class, its symbols: each box with its id.

    ``signs`` are the boxes of the glyphs whose kind is told apart, with their layer; noteheads
    are among the symbols. ``tuplet_digits`` and ``fingering_digits`` name the signs of tuplet
    numbers and of fingering, told by their outline; ``slashes`` are the signs that cross the stem
    of a grace note. Everything is in SVG units, ``units_per_inch`` of them to an inch of paper.
    """

    view_box: Box
    units_per_inch: float
    symbols: dict[SymbolClass, dict[Box, int]]
    shapes: list[Shape]
    signs: list[tuple[Layer, Box]]
    tuplet_digits: dict[Box, Kind]
    fingering_digits: dict[Box, Kind]
    slashes: set[Box]


def _numbers(*, value: str) -> list[float]:
    if _NUMBER.sub("", value).strip(" ,\t\r\n"):
        raise ValueError(f"The SVG coordinates {value} are not valid.")
    return [float(number) for number in _NUMBER.findall(value)]


def _cubic_extrema(*, start: float, first: float, second: float, end: float) -> list[float]:
    """Evaluate the cubic at its endpoints and at interior derivative roots."""
    a: float = end - start + 3 * (first - second)
    b: float = 2 * (start - 2 * first + second)
    c: float = first - start
    roots: tuple[float, ...] = ()
    if isclose(a, 0, abs_tol=1e-9):
        if not isclose(b, 0, abs_tol=1e-9):
            roots = (-c / b,)
    elif (discriminant := b * b - 4 * a * c) >= 0:
        root: float = sqrt(discriminant)
        roots = ((-b + root) / (2 * a), (-b - root) / (2 * a))

    values: list[float] = [start, end]
    for t in roots:
        if 0 < t < 1:
            u: float = 1 - t
            values.append(start * u**3 + 3 * first * u**2 * t + 3 * second * u * t**2 + end * t**3)
    return values


def _subpaths(*, element: ET.Element) -> list[_Subpath]:
    # the SVG matrix(a b c d e f), identity unless the element carries one
    a: float
    b: float
    c: float
    d: float
    e: float
    f: float
    a, b, c, d, e, f = 1.0, 0.0, 0.0, 1.0, 0.0, 0.0
    if transform := element.get("transform"):
        if not (transform.startswith("matrix(") and transform.endswith(")")):
            raise ValueError(f"The SVG path transform {transform} is not supported.")
        a, b, c, d, e, f = _numbers(value=transform[7:-1])

    parts: list[str] = _PATH_COMMAND.split(element.get("d", ""))
    if parts[0].strip() or len(parts) == 1 or parts[1] != "M":
        raise ValueError("The SVG path is not supported.")

    subpaths: list[_Subpath] = []
    for command, arguments in zip(parts[1::2], parts[2::2], strict=True):
        values: list[float] = _numbers(value=arguments)
        points: list[Point] = [
            (a * x + c * y + e, b * x + d * y + f)
            for x, y in zip(values[::2], values[1::2], strict=True)
        ]
        if command == "M" and points:
            subpaths.append(_Subpath(start=points[0], segments=[(point,) for point in points[1:]]))
        elif command == "L" and points:
            subpaths[-1].segments.extend((point,) for point in points)
        elif command == "C" and points and len(points) % 3 == 0:
            subpaths[-1].segments.extend(zip(points[::3], points[1::3], points[2::3], strict=True))
        elif command == "Z" and not points:
            subpaths[-1].segments.append((subpaths[-1].start,))
        else:
            raise ValueError(f"The SVG path command {command} is not valid.")
    return subpaths


def _path_box(*, subpaths: list[_Subpath]) -> Box:
    xs: list[float] = []
    ys: list[float] = []
    for subpath in subpaths:
        current: Point = subpath.start
        xs.append(current[0])
        ys.append(current[1])
        for segment in subpath.segments:
            end: Point = segment[-1]
            if len(segment) == 3:
                # a curve reaches past its end points but not as far as its control points
                xs.extend(
                    _cubic_extrema(
                        start=current[0], first=segment[0][0], second=segment[1][0], end=end[0]
                    )
                )
                ys.extend(
                    _cubic_extrema(
                        start=current[1], first=segment[0][1], second=segment[1][1], end=end[1]
                    )
                )
            else:
                xs.append(end[0])
                ys.append(end[1])
            current = end
    return Box(left=min(xs), top=min(ys), right=max(xs), bottom=max(ys))


def _contours(*, subpaths: list[_Subpath]) -> list[list[Point]]:
    """The outline of each subpath as points, its curves drawn in ``_CURVE_STEPS`` straight
    steps."""
    contours: list[list[Point]] = []
    for subpath in subpaths:
        contour: list[Point] = [subpath.start]
        for segment in subpath.segments:
            if len(segment) == 1:
                contour.append(segment[0])
                continue
            x0: float
            y0: float
            x0, y0 = contour[-1]
            for step in range(1, _CURVE_STEPS + 1):
                t: float = step / _CURVE_STEPS
                u: float = 1 - t
                contour.append(
                    (
                        u**3 * x0
                        + 3 * u * u * t * segment[0][0]
                        + 3 * u * t * t * segment[1][0]
                        + t**3 * segment[2][0],
                        u**3 * y0
                        + 3 * u * u * t * segment[0][1]
                        + 3 * u * t * t * segment[1][1]
                        + t**3 * segment[2][1],
                    )
                )
        contours.append(contour)
    return contours


def _points_of(*, subpaths: list[_Subpath]) -> list[Point]:
    """Every point of the subpaths, their curves' control points among them."""
    return [
        point
        for subpath in subpaths
        for point in (
            subpath.start,
            *(point for segment in subpath.segments for point in segment),
        )
    ]


def _stroke_shapes(*, ends: list[float], half: float, layer: Layer) -> list[Shape]:
    """The pieces of a stroked polyline through ``ends`` (x, y, x, y, ...), each a rectangle as wide
    as the stroke."""
    shapes: list[Shape] = []
    for (ax, ay), (bx, by) in pairwise(zip(ends[::2], ends[1::2], strict=True)):
        length: float = hypot(bx - ax, by - ay)
        if length == 0:
            continue
        nx: float = -(by - ay) / length * half
        ny: float = (bx - ax) / length * half
        corners: list[Point] = [
            (ax + nx, ay + ny),
            (bx + nx, by + ny),
            (bx - nx, by - ny),
            (ax - nx, ay - ny),
        ]
        shapes.append(Shape(layer=layer, contours=[corners], even_odd=False))
    return shapes


def _stem_box(*, element: ET.Element) -> Box:
    """A stem is a stroked vertical line, not a path: its width is the stroke's."""
    x1: float
    y1: float
    x2: float
    y2: float
    x1, y1, x2, y2 = _numbers(value=element.get("points", ""))
    if not isclose(x1, x2) or element.get("transform"):
        raise ValueError("The SVG stem geometry is not supported.")
    radius: float = float(element.get("stroke-width", "1")) / 2
    return Box(left=x1 - radius, top=min(y1, y2), right=x1 + radius, bottom=max(y1, y2))


def read_svg_page(*, path: Path) -> SvgPage:
    root: ET.Element = ET.parse(path).getroot()
    left: float
    top: float
    width: float
    height: float
    left, top, width, height = _numbers(value=root.get("viewBox", ""))
    if width <= 0 or height <= 0:
        raise ValueError(f"{path.name} has an invalid viewBox.")
    paper_width: str = root.get("width", "")
    if not paper_width.endswith("mm") or float(paper_width[:-2]) <= 0:
        raise ValueError(f"{path.name} has no page width in millimetres.")

    found: list[tuple[SymbolClass, Box]] = []
    shapes: list[Shape] = []
    signs: list[tuple[Layer, Box]] = []
    tuplet_digits: dict[Box, Kind] = {}
    fingering_digits: dict[Box, Kind] = {}
    slashes: set[Box] = set()
    for element in root:
        tag: str = element.tag.rpartition("}")[2]
        css_class: str = element.get("class", "")
        # white is not drawn music: the sheet under the page has no class, and a name written inside
        # a notehead is cut out of it in white under the head's own class
        if tag not in ("path", "polyline") or (
            css_class in ("", "Note") and element.get("fill", "").lower() == "#ffffff"
        ):
            continue
        layer: Layer = SVG_LAYERS.get(css_class, Layer.OTHER)

        subpaths: list[_Subpath] = []
        if tag == "path":
            subpaths = _subpaths(element=element)
            shapes.append(
                Shape(
                    layer=layer,
                    contours=_contours(subpaths=subpaths),
                    even_odd=element.get("fill-rule") == "evenodd",
                )
            )
            # a glyph is a path; the dashes of an octave line are polylines
            if layer in LAYER_KINDS and layer is not Layer.NOTEHEAD:
                signs.append((layer, _path_box(subpaths=subpaths)))
            if layer is Layer.TUPLET:
                digit: Kind | None = digit_of(points=_points_of(subpaths=subpaths))
                if digit is not None:
                    tuplet_digits[_path_box(subpaths=subpaths)] = digit
            if layer is Layer.FINGERING:
                finger: Kind | None = FINGERING_DIGITS.get(
                    outline_key(points=_points_of(subpaths=subpaths))
                )
                if finger is not None:
                    fingering_digits[_path_box(subpaths=subpaths)] = finger
        else:
            # a polyline is only stroked: each piece of it is a rectangle as wide as the stroke
            if element.get("transform"):
                raise ValueError("The SVG polyline transform is not supported.")
            ends: list[float] = _numbers(value=element.get("points", ""))
            half: float = float(element.get("stroke-width", "1")) / 2
            # the slash of a grace note is a stroke, not a glyph, and is a sign all the same
            if css_class == "StemSlash":
                slash: Box = Box(
                    left=min(ends[::2]) - half,
                    top=min(ends[1::2]) - half,
                    right=max(ends[::2]) + half,
                    bottom=max(ends[1::2]) + half,
                )
                signs.append((layer, slash))
                slashes.add(slash)
            shapes.extend(_stroke_shapes(ends=ends, half=half, layer=layer))

        kind: SymbolClass | None = SVG_CLASSES.get(css_class)
        if kind is None:
            continue

        box: Box
        if kind is SymbolClass.STEM:
            box = _stem_box(element=element)
        elif subpaths:
            box = _path_box(subpaths=subpaths)
        else:
            raise ValueError(f"The SVG geometry of a {kind} is not supported.")
        found.append((kind, box))

    # noteheads and stems are numbered first, the rest after them, each in document order
    found.sort(key=lambda item: item[0] not in (SymbolClass.NOTEHEAD, SymbolClass.STEM))
    symbols: dict[SymbolClass, dict[Box, int]] = {SymbolClass.NOTEHEAD: {}, SymbolClass.STEM: {}}
    next_id: int = 0
    for kind, box in found:
        boxes: dict[Box, int] = symbols.setdefault(kind, {})
        if box not in boxes:
            boxes[box] = next_id
            next_id += 1

    view_box: Box = Box(left=left, top=top, right=left + width, bottom=top + height)
    units_per_inch: float = width / (float(paper_width[:-2]) / 25.4)
    return SvgPage(
        view_box=view_box,
        units_per_inch=units_per_inch,
        symbols=symbols,
        shapes=shapes,
        signs=signs,
        tuplet_digits=tuplet_digits,
        fingering_digits=fingering_digits,
        slashes=slashes,
    )
