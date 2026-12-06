"""Annotated pages at the network's scale, and the signs their labels hold."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from omr.dataset.labels.formats import ScoreAnnotations
from omr.read.kinds import Kind
from omr.read.layers import OUTPUTS, Layer
from omr.read.marks import Mark, find_marks
from omr.read.page import PageImage, prepare_page, resample
from omr.read.staves import Staff, find_staves
from omr.read.symbols import SIGN_LAYERS, PageSymbols, PlacedSign, painted_symbols

# the pieces of each part: training, checking while it is built, and the final test
# in the project's data folder, beside src/
SPLIT: Path = Path(__file__).parents[3] / "data" / "split.json"
_HEAD_SIGMA: float = 1.5
_HEAD_RADIUS: int = 4


@dataclass(frozen=True, slots=True)
class LabelledPage:
    """A page at the network's scale with its sides padded to ``SIDE_DIVISOR``.

    ``targets`` has one plane per output in 0..255, the last one a soft dot on each notehead
    centre; ``known`` is False where the labels say nothing. ``scale`` is (x, y) pixels here to a
    pixel of the page image.
    """

    ink: NDArray[np.uint8]
    targets: NDArray[np.uint8]
    known: NDArray[np.bool_]
    heads: NDArray[np.float32]
    scale: tuple[float, float]


def split_part(*, split: Path, part: str) -> frozenset[str]:
    """The names of the pieces of one part (``train``, ``val`` or ``test``) of ``split.json``.

    A piece named in two parts would carry what is learned into what is checked, so that is refused.
    """
    parts: dict[str, list[str]] = json.loads(split.read_text(encoding="utf-8"))
    named: list[str] = [piece for pieces in parts.values() for piece in pieces]
    twice: list[str] = sorted({piece for piece in named if named.count(piece) > 1})
    if twice:
        raise ValueError(f"Pieces are named in more than one part of {split}: {', '.join(twice)}.")
    return frozenset(parts[part])


def find_pages(
    *, sources: Sequence[Path], excluded_fonts: Sequence[str], pieces: frozenset[str] | None = None
) -> list[Path]:
    """The ``page-N.npz`` files named by the sources: files themselves or everything under a folder.

    Annotations lie in ``<font>/<piece>/``, so a font is left out by the folder two above the page.
    With ``pieces`` only theirs are taken, and each of them must be there.
    """
    pages: list[Path] = []
    for source in sources:
        found: list[Path] = [source] if source.is_file() else sorted(source.rglob("page-*.npz"))
        if not found:
            raise ValueError(f"There are no annotated pages in {source}.")
        pages.extend(
            path
            for path in found
            if path.parent.parent.name not in excluded_fonts
            and (pieces is None or path.parent.name in pieces)
        )
    if pieces is not None:
        missing: list[str] = sorted(pieces - {path.parent.name for path in pages})
        if missing:
            raise ValueError(f"There are no pages of {', '.join(missing)}.")
    if not pages:
        raise ValueError("Every page was left out.")
    return pages


def load_page(*, path: Path) -> LabelledPage:
    """The page of ``page-N.npz``: its picture prepared as for recognition, and its labels brought
    to the same scale."""
    with np.load(path) as labels:
        layers: NDArray[np.bool_] = labels["layers"]
        ignore: NDArray[np.bool_] = labels["ignore"]
        heads: NDArray[np.float32] = labels["heads"]
        layer_names: list[str] = [str(name) for name in labels["layer_names"]]
    # labels built with another list of layers would be read into the wrong planes
    if layer_names != [layer.value for layer in Layer]:
        raise ValueError(f"{path} holds labels of other layers: build them again.")
    with Image.open(path.with_suffix(".png")) as image:
        grey: NDArray[np.uint8] = np.array(image.convert("L"))
    try:
        prepared: PageImage = prepare_page(grey=grey)
    except ValueError as error:
        raise ValueError(f"{path}: {error}") from error

    height: int
    width: int
    height, width = grey.shape
    out_width: int = round(width * prepared.scale[0])
    out_height: int = round(height * prepared.scale[1])
    ink: NDArray[np.uint8] = prepared.ink
    sides: tuple[int, int] = (ink.shape[0], ink.shape[1])
    targets: NDArray[np.uint8] = np.zeros((OUTPUTS, *sides), dtype=np.uint8)
    for index, layer in enumerate(layers):
        # a pixel of the smaller page is in a layer when the layer covers half of it
        shrunk: NDArray[np.uint8] = resample(
            plane=layer.astype(np.uint8) * 255, size=(out_width, out_height)
        )
        targets[index, :out_height, :out_width] = (shrunk >= 128) * np.uint8(255)
    known: NDArray[np.bool_] = np.ones(sides, dtype=bool)
    known[:out_height, :out_width] = (
        resample(plane=ignore.astype(np.uint8) * 255, size=(out_width, out_height)) < 128
    )

    moved: NDArray[np.float32] = (
        heads * np.array((out_width / width, out_height / height), dtype=np.float32)
    ).astype(np.float32)
    offsets: NDArray[np.int_] = np.arange(-_HEAD_RADIUS, _HEAD_RADIUS + 1)
    for x, y in moved:
        xs: NDArray[np.int_] = int(x) + offsets
        ys: NDArray[np.int_] = int(y) + offsets
        xs = xs[(xs >= 0) & (xs < sides[1])]
        ys = ys[(ys >= 0) & (ys < sides[0])]
        distances: NDArray[np.float64] = (xs[None, :] + 0.5 - x) ** 2 + (ys[:, None] + 0.5 - y) ** 2
        dot: NDArray[np.uint8] = np.round(255 * np.exp(-distances / (2 * _HEAD_SIGMA**2))).astype(
            np.uint8
        )
        region: tuple[int, slice, slice] = (
            OUTPUTS - 1,
            slice(ys[0], ys[-1] + 1),
            slice(xs[0], xs[-1] + 1),
        )
        targets[region] = np.maximum(targets[region], dot)
    return LabelledPage(
        ink=ink,
        targets=targets,
        known=known,
        heads=moved,
        scale=(out_width / width, out_height / height),
    )


# a mark is a sign when their boxes share at least this much of the two together
_SAME: float = 0.5


@dataclass(frozen=True, slots=True)
class Sign:
    """A labelled sign on the network's page; its box is (left, top, right, bottom)."""

    layer: Layer
    kind: Kind
    box: tuple[float, float, float, float]


def read_signs(*, path: Path, page: LabelledPage) -> list[Sign]:
    """The labelled signs of ``page-N.npz``, from the ``annotations.json`` beside it."""
    annotations: ScoreAnnotations = json.loads(
        (path.parent / "annotations.json").read_text(encoding="utf-8")
    )
    number: int = int(path.stem.rpartition("-")[2])
    x_scale: float
    y_scale: float
    x_scale, y_scale = page.scale
    return [
        Sign(
            layer=Layer(sign["layer"]),
            kind=Kind(sign["kind"]),
            box=(
                sign["bbox"][0] * x_scale,
                sign["bbox"][1] * y_scale,
                sign["bbox"][2] * x_scale,
                sign["bbox"][3] * y_scale,
            ),
        )
        for sign in annotations["pages"][number - 1]["signs"]
    ]


def label_symbols(*, path: Path, page: LabelledPage) -> PageSymbols:
    """The symbols of ``page-N.npz`` from its labels, in the form recognition gives them."""
    kinds: list[tuple[float, float, Kind]] = []
    signs: list[PlacedSign] = []
    for sign in read_signs(path=path, page=page):
        if sign.layer is Layer.NOTEHEAD:
            kinds.append(
                ((sign.box[0] + sign.box[2]) / 2, (sign.box[1] + sign.box[3]) / 2, sign.kind)
            )
        elif sign.layer in SIGN_LAYERS:
            signs.append(PlacedSign(layer=sign.layer, kind=sign.kind, box=sign.box))
    heads: list[PlacedSign] = []
    for x, y in page.heads:
        near: list[Kind] = [kind for kx, ky, kind in kinds if (kx - x) ** 2 + (ky - y) ** 2 <= 64]
        heads.append(
            PlacedSign(
                layer=Layer.NOTEHEAD,
                kind=near[0] if near else Kind.HEAD_BLACK,
                box=(float(x) - 10, float(y) - 8, float(x) + 10, float(y) + 8),
            )
        )

    return painted_symbols(
        planes=(page.targets[: len(Layer)] >= 128) & page.known,
        staves=find_staves(image=255 - page.ink),
        heads=heads,
        signs=signs,
    )


def match_signs(*, marks: Sequence[Mark], signs: Sequence[Sign]) -> list[int | None]:
    """For each mark the index of the sign of its layer that its box covers best, if any."""
    boxes: NDArray[np.float64] = np.array([sign.box for sign in signs], dtype=np.float64)
    boxes = boxes.reshape(-1, 4)
    matches: list[int | None] = []
    for mark in marks:
        of_layer: NDArray[np.bool_] = np.array(
            [sign.layer is mark.layer for sign in signs], dtype=bool
        )
        right: int = mark.left + mark.width
        bottom: int = mark.top + mark.height
        shared: NDArray[np.float64] = np.clip(
            np.minimum(boxes[:, 2], right) - np.maximum(boxes[:, 0], mark.left), 0, None
        ) * np.clip(np.minimum(boxes[:, 3], bottom) - np.maximum(boxes[:, 1], mark.top), 0, None)
        together: NDArray[np.float64] = (
            (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
            + mark.width * mark.height
            - shared
        )
        covered: NDArray[np.float64] = np.where(of_layer, shared / together, 0.0)
        best: int = int(covered.argmax()) if len(covered) else 0
        matches.append(best if len(covered) and covered[best] >= _SAME else None)
    return matches


def page_marks(
    *, page: LabelledPage, layers: NDArray[np.bool_], heads: NDArray[np.float64]
) -> list[Mark]:
    """The marks of a page from planes of it, the labels' or the network's."""
    staves: list[Staff] = find_staves(image=255 - page.ink)
    return find_marks(layers=layers, heads=heads, staves=staves)
