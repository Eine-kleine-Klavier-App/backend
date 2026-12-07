"""The crops the classifier learns from: marks of annotated pages with the kind each one is."""

import random
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from numpy.typing import NDArray

from omr.dataset.pages import (
    LabelledPage,
    Sign,
    load_page,
    match_signs,
    page_marks,
    read_signs,
)
from omr.read.kinds import LAYER_KINDS, Kind
from omr.read.layers import Layer
from omr.read.marks import Mark
from omr.read.networks import CROP_WIDTH, cut_crop

# specks of "not a sign" taken from one page, off other paint and off random places
_OTHER_PER_PAGE: int = 12
_EMPTY_PER_PAGE: int = 4


@dataclass(frozen=True, slots=True)
class Sample:
    """A crop to learn from: its two planes and what it is."""

    crop: NDArray[np.uint8]
    kind: Kind


def _speck(*, layer: Layer, left: int, top: int, mask: NDArray[np.bool_]) -> Mark:
    return Mark(
        layer=layer,
        left=left,
        top=top,
        width=mask.shape[1],
        height=mask.shape[0],
        mask=mask,
    )


def page_samples(*, path: Path, seed: int) -> list[Sample]:
    """Every labelled sign of the page as the marks of its labels give it, and some non-signs.

    A mark of the labels that matches no labelled sign is left out: its kind is unknown.
    """
    page: LabelledPage = load_page(path=path)
    rng: random.Random = random.Random(f"{seed}/{path}")
    layers: NDArray[np.bool_] = (page.targets[: len(Layer)] >= 128) & page.known
    marks: list[Mark] = page_marks(page=page, layers=layers, heads=page.heads.astype(np.float64))
    signs: list[Sign] = read_signs(path=path, page=page)
    matches: list[int | None] = match_signs(marks=marks, signs=signs)
    samples: list[Sample] = [
        Sample(crop=cut_crop(ink=page.ink, mark=mark), kind=signs[match].kind)
        for mark, match in zip(marks, matches, strict=True)
        if match is not None and signs[match].kind in LAYER_KINDS[mark.layer]
    ]
    # the brackets of tuplets are painted with their numbers and are no sign
    samples.extend(
        Sample(crop=cut_crop(ink=page.ink, mark=mark), kind=Kind.NONE)
        for mark, match in zip(marks, matches, strict=True)
        if match is None and mark.layer is Layer.TUPLET
    )

    # paint of no kind, such as pedal lines and words
    other: NDArray[np.uint8] = layers[list(Layer).index(Layer.OTHER)].astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(other)
    specks: list[Mark] = []
    for blob in rng.sample(range(1, count), min(_OTHER_PER_PAGE, count - 1)):
        left: int
        top: int
        width: int
        height: int
        left, top, width, height = stats[blob, :4].tolist()
        # an end of a long line, such as a pedal's hook, looks like what the network paints by
        # mistake
        if width > CROP_WIDTH // 2:
            left += rng.choice((0, width - CROP_WIDTH // 2))
            width = CROP_WIDTH // 2
        mask: NDArray[np.bool_] = labels[top : top + height, left : left + width] == blob
        specks.append(_speck(layer=Layer.OTHER, left=left, top=top, mask=mask))
    ink_rows: NDArray[np.int_]
    ink_columns: NDArray[np.int_]
    ink_rows, ink_columns = np.nonzero(page.ink >= 128)
    for _ in range(_EMPTY_PER_PAGE if len(ink_rows) else 0):
        spot: int = rng.randrange(len(ink_rows))
        left = max(0, int(ink_columns[spot]) - rng.randrange(8))
        top = max(0, int(ink_rows[spot]) - rng.randrange(8))
        mask = page.ink[top : top + rng.randrange(4, 16), left : left + rng.randrange(4, 16)] >= 128
        specks.append(_speck(layer=Layer.OTHER, left=left, top=top, mask=mask))
    # a speck that is really a labelled sign would teach the opposite of the truth
    for speck in specks:
        inside: bool = any(
            sign.box[0] <= speck.left + speck.width / 2 <= sign.box[2]
            and sign.box[1] <= speck.top + speck.height / 2 <= sign.box[3]
            for sign in signs
        )
        if not inside:
            samples.append(Sample(crop=cut_crop(ink=page.ink, mark=speck), kind=Kind.NONE))
    return samples
