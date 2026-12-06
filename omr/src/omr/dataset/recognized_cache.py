"""Recognized pages kept on disk, so that a check of the rules does not run the networks again.

A page is stored under a key made of its picture, the weights of both networks and the text of
the code that recognizes it: a change in any of them recognizes the page anew."""

import hashlib
import os
from collections.abc import Sequence
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from omr.read.kinds import Kind
from omr.read.layers import Layer
from omr.read.marks import Mark
from omr.read.networks import Networks
from omr.read.page import PageImage, prepare_page
from omr.read.recognized import Names, RecognizedPage, recognize_page

# the files whose text decides what a recognized page holds
_SOURCES: tuple[str, ...] = (
    "read/kinds.py",
    "read/layers.py",
    "read/marks.py",
    "read/networks.py",
    "read/page.py",
    "read/recognized.py",
    "read/staves.py",
)
# the digest of the weights and the code, worked out once for each pair of networks
_DIGESTS: dict[int, bytes] = {}


def read_page(*, path: Path, networks: Networks, cache: Path | None) -> RecognizedPage:
    """The recognized page of the picture beside ``path``, through the cache if one is given."""
    if cache is not None:
        return recognized(path=path, networks=networks, cache=cache)
    with Image.open(path.with_suffix(".png")) as picture:
        grey: NDArray[np.uint8] = np.array(picture.convert("L"))
    return recognize_page(image=prepare_page(grey=grey), networks=networks)


def recognized(*, path: Path, networks: Networks, cache: Path) -> RecognizedPage:
    """The page of the picture beside ``path``, from the cache or recognized and stored there."""
    picture: Path = path.with_suffix(".png")
    if id(networks) not in _DIGESTS:
        digest: hashlib._Hash = hashlib.sha256()
        for name in _SOURCES:
            digest.update((Path(__file__).parents[1] / name).read_bytes())
        digest.update(networks.digest)
        _DIGESTS[id(networks)] = digest.digest()
    key: str = hashlib.sha256(picture.read_bytes() + _DIGESTS[id(networks)]).hexdigest()
    stored: Path = cache / f"{key}.npz"
    with Image.open(picture) as opened:
        grey: NDArray[np.uint8] = np.array(opened.convert("L"))
    image: PageImage = prepare_page(grey=grey)
    layers: list[Layer] = list(Layer)
    kinds: list[Kind] = list(Kind)

    if stored.is_file():
        with np.load(stored) as held:
            shape: tuple[int, ...] = tuple(held["shape"].tolist())
            planes: NDArray[np.bool_] = (
                np.unpackbits(held["planes"], count=int(np.prod(shape))).reshape(shape).astype(bool)
            )
            meta: NDArray[np.int64] = held["marks"]
            bits: NDArray[np.bool_] = np.unpackbits(held["masks"]).astype(bool)
            marks: list[Mark] = []
            start: int = 0
            for layer, left, top, width, height in meta.tolist():
                mask: NDArray[np.bool_] = bits[start : start + width * height]
                marks.append(
                    Mark(
                        layer=layers[layer],
                        left=left,
                        top=top,
                        width=width,
                        height=height,
                        mask=mask.reshape(height, width),
                    )
                )
                start += width * height
            offered: list[tuple[Kind, float]] = [
                (kinds[index], chance)
                for index, chance in zip(
                    held["kinds"].tolist(), held["chances"].tolist(), strict=True
                )
            ]
            names: list[Names] = []
            first: int = 0
            for count in held["counts"].tolist():
                names.append(tuple(offered[first : first + count]))
                first += count
            return RecognizedPage(
                image=image, planes=planes, heads=held["heads"], marks=marks, names=names
            )

    found: RecognizedPage = recognize_page(image=image, networks=networks)
    masks: Sequence[NDArray[np.bool_]] = [mark.mask.ravel() for mark in found.marks]
    cache.mkdir(parents=True, exist_ok=True)
    # written aside and moved into place, so a reader never meets half a page
    aside: Path = cache / f"{key}.{os.getpid()}.part.npz"
    np.savez_compressed(
        aside,
        shape=np.array(found.planes.shape),
        planes=np.packbits(found.planes),
        heads=found.heads,
        marks=np.array(
            [(layers.index(p.layer), p.left, p.top, p.width, p.height) for p in found.marks],
            dtype=np.int64,
        ).reshape(-1, 5),
        masks=np.packbits(np.concatenate(masks) if masks else np.zeros(0, dtype=bool)),
        # the names of all marks one after another, and how many each mark has
        counts=np.array([len(names) for names in found.names], dtype=np.int64),
        kinds=np.array(
            [kinds.index(kind) for names in found.names for kind, _ in names], dtype=np.int64
        ),
        chances=np.array(
            [chance for names in found.names for _, chance in names], dtype=np.float64
        ),
    )
    aside.replace(stored)
    return found
