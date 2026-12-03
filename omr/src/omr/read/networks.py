"""The two trained networks, loaded and run: the paint of a page and the scores of its marks.

They run as ONNX on the processor (``train/export.py`` writes them), so reading needs no torch."""

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime  # type: ignore[import-untyped]
from numpy.typing import NDArray
from scipy.special import expit  # type: ignore[import-untyped]

from omr.read.kinds import LAYER_KINDS, Kind
from omr.read.layers import Layer
from omr.read.marks import Mark, find_heads

# the names of the networks' inputs in their files
INK: str = "ink"
CROPS: str = "crops"
# the tallest sign, a treble clef, is about 115 pixels on the network's page
CROP_HEIGHT: int = 128
CROP_WIDTH: int = 64
_BATCH: int = 256


def cut_crop(*, ink: NDArray[np.uint8], mark: Mark) -> NDArray[np.uint8]:
    """The window around the mark: the page's ink, and in the second plane the mark itself."""
    crop: NDArray[np.uint8] = np.zeros((2, CROP_HEIGHT, CROP_WIDTH), dtype=np.uint8)
    top: int = mark.top + mark.height // 2 - CROP_HEIGHT // 2
    left: int = mark.left + mark.width // 2 - CROP_WIDTH // 2
    from_top: int = max(0, top)
    from_left: int = max(0, left)
    to_bottom: int = min(ink.shape[0], top + CROP_HEIGHT)
    to_right: int = min(ink.shape[1], left + CROP_WIDTH)
    crop[0, from_top - top : to_bottom - top, from_left - left : to_right - left] = ink[
        from_top:to_bottom, from_left:to_right
    ]

    # a mark larger than the window keeps its middle
    own_top: int = max(mark.top, from_top)
    own_left: int = max(mark.left, from_left)
    own_bottom: int = min(mark.top + mark.height, to_bottom)
    own_right: int = min(mark.left + mark.width, to_right)
    crop[1, own_top - top : own_bottom - top, own_left - left : own_right - left] = mark.mask[
        own_top - mark.top : own_bottom - mark.top,
        own_left - mark.left : own_right - mark.left,
    ] * np.uint8(255)
    return crop


def scores_of(
    *, classifier: onnxruntime.InferenceSession, ink: NDArray[np.uint8], marks: Sequence[Mark]
) -> list[tuple[list[Kind], NDArray[np.float32]]]:
    """For each mark the kinds of its layer and "not a sign", and the network's score of each."""
    kinds: list[Kind] = list(Kind)
    scores: list[tuple[list[Kind], NDArray[np.float32]]] = []
    for start in range(0, len(marks), _BATCH):
        batch: Sequence[Mark] = marks[start : start + _BATCH]
        crops: NDArray[np.float32] = np.stack(
            [cut_crop(ink=ink, mark=mark) for mark in batch]
        ).astype(np.float32) / np.float32(255)
        logits: NDArray[np.float32] = classifier.run(None, {CROPS: crops})[0]
        for mark, row in zip(batch, logits, strict=True):
            allowed: list[Kind] = [*LAYER_KINDS[mark.layer], Kind.NONE]
            scores.append((allowed, row[[kinds.index(kind) for kind in allowed]]))
    return scores


_THRESHOLD: float = 0.5


@dataclass(frozen=True, slots=True)
class Networks:
    pixels: onnxruntime.InferenceSession
    classifier: onnxruntime.InferenceSession
    # what the classifier's scores are divided by, fitted when it is calibrated
    temperature: float
    # whether the classifier learned the digits of tuplets: without it their names say nothing
    tuplets: bool
    # of both files: pages recognized by other weights are told apart by it
    digest: bytes


def _session(*, path: Path) -> tuple[onnxruntime.InferenceSession, dict[str, Any]]:
    """The network of the file ``path``, ready to run, and what its metadata says."""
    # a whole page takes gigabytes; kept between runs they would not fit a server of 8 GB
    options: onnxruntime.SessionOptions = onnxruntime.SessionOptions()
    options.enable_cpu_mem_arena = False
    options.enable_mem_pattern = False
    session: onnxruntime.InferenceSession = onnxruntime.InferenceSession(
        path, sess_options=options, providers=["CPUExecutionProvider"]
    )
    metadata: dict[str, Any] = {
        key: json.loads(value) for key, value in session.get_modelmeta().custom_metadata_map.items()
    }
    return session, metadata


def load_pixels(*, path: Path) -> onnxruntime.InferenceSession:
    """The trained network of pixels, ready to paint pages. Raises ``ValueError`` when it was
    trained on other layers."""
    pixels: onnxruntime.InferenceSession
    metadata: dict[str, Any]
    pixels, metadata = _session(path=path)
    if metadata["layers"] != [layer.value for layer in Layer]:
        raise ValueError("The pixel model was trained on other layers.")
    return pixels


def load_networks(*, pixel_model: Path, classifier: Path) -> Networks:
    """The trained networks, ready to read pages."""
    pixels: onnxruntime.InferenceSession = load_pixels(path=pixel_model)
    signs: onnxruntime.InferenceSession
    named: dict[str, Any]
    signs, named = _session(path=classifier)
    if named["kinds"] != [kind.value for kind in Kind]:
        raise ValueError("The classifier was trained on other kinds.")
    return Networks(
        pixels=pixels,
        classifier=signs,
        temperature=named["temperature"],
        tuplets=named["tuplets"],
        digest=hashlib.sha256(pixel_model.read_bytes() + classifier.read_bytes()).digest(),
    )


def paint(
    *, pixels: onnxruntime.InferenceSession, ink: NDArray[np.uint8]
) -> tuple[NDArray[np.bool_], NDArray[np.float64]]:
    """The paint of each layer of a page's ``ink`` and the notehead centres."""
    plane: NDArray[np.float32] = ink[None, None].astype(np.float32) / np.float32(255)
    logits: NDArray[np.float32] = pixels.run(None, {INK: plane})[0]
    chances: NDArray[np.float32] = expit(logits[0])
    return chances[:-1] > _THRESHOLD, find_heads(head_map=chances[-1])
