"""Random crops of annotated pages, distorted, for training the pixel network."""

import random
from collections.abc import Iterator, Sequence
from pathlib import Path

import cv2
import numpy as np
import torch
from numpy.typing import NDArray
from torch import Tensor
from torch.utils.data import IterableDataset, get_worker_info

from omr.dataset.pages import LabelledPage, load_page

# crops held back and handed out in random order, so a batch mixes several pages
_SHUFFLED: int = 256
# how far a crop is distorted at most: the ink's tone, which makes strokes thinner or thicker
# (an exponent, by its logarithm), the turn in degrees, the slant and the blur in pixels
_TONE: float = 0.5
_TURN: float = 1.0
_SLANT: float = 0.02
_BLUR: float = 0.8


def distort(
    *,
    ink: NDArray[np.uint8],
    targets: NDArray[np.uint8],
    known: NDArray[np.bool_],
    rng: random.Random,
) -> tuple[NDArray[np.uint8], NDArray[np.uint8], NDArray[np.bool_]]:
    """A crop as another printing might give it: strokes a little thinner or thicker, the whole a
    little turned, slanted and blurred. The labels move with the ink; what comes in from outside
    the crop is unknown."""
    height: int
    width: int
    height, width = ink.shape
    move: NDArray[np.float64] = np.array(
        cv2.getRotationMatrix2D((width / 2, height / 2), rng.uniform(-_TURN, _TURN), 1.0),
        dtype=np.float64,
    )
    slant: float = rng.uniform(-_SLANT, _SLANT)
    move[0] += slant * np.array((0.0, 1.0, -height / 2))
    size: tuple[int, int] = (width, height)

    moved: NDArray[np.uint8] = np.asarray(
        cv2.warpAffine(ink, move, size, flags=cv2.INTER_LINEAR), dtype=np.uint8
    )
    toned: NDArray[np.float64] = (moved / 255) ** np.exp(rng.uniform(-_TONE, _TONE)) * 255
    drawn: NDArray[np.uint8] = np.round(toned).astype(np.uint8)
    sigma: float = rng.uniform(0, _BLUR)
    if rng.random() < 0.5 and sigma > 0.1:
        drawn = np.asarray(cv2.GaussianBlur(drawn, (0, 0), sigma), dtype=np.uint8)

    planes: NDArray[np.uint8] = np.stack(
        [
            np.asarray(cv2.warpAffine(plane, move, size, flags=cv2.INTER_LINEAR), dtype=np.uint8)
            for plane in targets
        ]
    )
    # every plane but that of the head centres is in or out
    planes[:-1] = (planes[:-1] >= 128) * np.uint8(255)
    inside: NDArray[np.bool_] = (
        np.asarray(
            cv2.warpAffine(known.astype(np.uint8), move, size, flags=cv2.INTER_NEAREST),
            dtype=np.uint8,
        )
        > 0
    )
    return drawn, planes, inside


class CropDataset(IterableDataset[tuple[Tensor, Tensor, Tensor]]):
    """Square crops without end: ink, targets and which pixels count, all in 0..1."""

    def __init__(
        self,
        *,
        pages: Sequence[Path],
        crop: int,
        crops_per_page: int,
        seed: int,
        distorted: bool = False,
    ) -> None:
        self._distorted: bool = distorted
        self._pages: list[Path] = list(pages)
        self._crop: int = crop
        self._crops_per_page: int = crops_per_page
        self._seed: int = seed

    def __iter__(self) -> Iterator[tuple[Tensor, Tensor, Tensor]]:
        # each loader worker draws its own pages
        worker = get_worker_info()
        number: int = worker.id if worker else 0
        cv2.setNumThreads(1)
        # the pages of each piece, in all its fonts
        pieces: dict[str, list[Path]] = {}
        for path in self._pages:
            pieces.setdefault(path.parent.name, []).append(path)
        names: list[str] = sorted(pieces)
        rng: random.Random = random.Random(self._seed * 1000 + number)
        held: list[tuple[Tensor, Tensor, Tensor]] = []
        while True:
            # every piece gives one page per round, so a long piece weighs no more than a short one
            rng.shuffle(names)
            for name in names:
                page: LabelledPage = load_page(path=rng.choice(pieces[name]))
                height: int
                width: int
                height, width = page.ink.shape
                for index in range(self._crops_per_page):
                    left: int = rng.randrange(max(1, width - self._crop + 1))
                    top: int = rng.randrange(max(1, height - self._crop + 1))
                    # much of a page is empty: every other crop is taken around a notehead
                    if index % 2 and len(page.heads):
                        x, y = page.heads[rng.randrange(len(page.heads))]
                        left = int(x) - rng.randrange(self._crop)
                        top = int(y) - rng.randrange(self._crop)
                        left = min(max(0, left), max(0, width - self._crop))
                        top = min(max(0, top), max(0, height - self._crop))
                    rows: slice = slice(top, top + self._crop)
                    columns: slice = slice(left, left + self._crop)
                    ink: NDArray[np.uint8] = page.ink[rows, columns].copy()
                    targets: NDArray[np.uint8] = page.targets[:, rows, columns].copy()
                    known: NDArray[np.bool_] = page.known[rows, columns].copy()
                    if self._distorted:
                        ink, targets, known = distort(
                            ink=ink, targets=targets, known=known, rng=rng
                        )
                    held.append(
                        (
                            torch.from_numpy(ink[None]).float() / 255,
                            torch.from_numpy(targets).float() / 255,
                            torch.from_numpy(known[None]).float(),
                        )
                    )
                    if len(held) >= _SHUFFLED:
                        yield held.pop(rng.randrange(len(held)))
