"""A page as the networks see it: the paint of each layer, its marks and what each may be."""

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import onnxruntime  # type: ignore[import-untyped]
from numpy.typing import NDArray
from scipy.special import softmax  # type: ignore[import-untyped]

from omr.read.kinds import Kind
from omr.read.layers import Layer
from omr.read.marks import Mark, find_marks
from omr.read.networks import Networks, paint, scores_of
from omr.read.page import PageImage

# a name is handed on with at least this chance; the likeliest one always
_OFFERED: float = 0.01

# what a mark may be, with the chance of each, the likeliest first
type Names = tuple[tuple[Kind, float], ...]


@dataclass(frozen=True, slots=True)
class RecognizedPage:
    """What a page holds: ``planes`` has the paint of each ``Layer``, ``heads`` the (x, y) of each
    notehead centre, and ``names`` what each mark may be."""

    image: PageImage
    planes: NDArray[np.bool_]
    heads: NDArray[np.float64]
    marks: Sequence[Mark]
    names: Sequence[Names]


def name_marks(
    *,
    classifier: onnxruntime.InferenceSession,
    ink: NDArray[np.uint8],
    marks: Sequence[Mark],
    temperature: float = 1.0,
) -> list[Names]:
    """What each mark may be. ``temperature``, fitted on pages not learned from, makes the
    chances honest: the network on its own is surer than it is right."""
    named: list[Names] = []
    for allowed, scores in scores_of(classifier=classifier, ink=ink, marks=marks):
        chances: list[float] = softmax(scores / temperature).tolist()
        ordered: list[tuple[Kind, float]] = sorted(
            zip(allowed, chances, strict=True), key=lambda item: -item[1]
        )
        named.append(
            (ordered[0], *(item for item in ordered[1:] if item[1] >= _OFFERED)),
        )
    return named


def recognize_page(*, image: PageImage, networks: Networks) -> RecognizedPage:
    planes: NDArray[np.bool_]
    heads: NDArray[np.float64]
    planes, heads = paint(pixels=networks.pixels, ink=image.ink)
    marks: list[Mark] = find_marks(layers=planes, heads=heads, staves=image.staves)
    names: list[Names] = name_marks(
        classifier=networks.classifier,
        ink=image.ink,
        marks=marks,
        temperature=networks.temperature,
    )
    if not networks.tuplets:
        names = [
            ((Kind.NONE, 1.0),) if mark.layer is Layer.TUPLET else offered
            for mark, offered in zip(marks, names, strict=True)
        ]
    return RecognizedPage(image=image, planes=planes, heads=heads, marks=marks, names=names)
