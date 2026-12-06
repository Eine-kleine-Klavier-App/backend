"""Labelled pages: those of a part of the split and nothing of another, and the labels of other
layers refused."""

import json
import tempfile
from pathlib import Path

import numpy as np
import pytest

from omr.dataset.pages import SPLIT, find_pages, load_page, split_part
from omr.read.layers import Layer


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for font in ("Leland", "Petaluma"):
        for piece in ("learned", "checked", "tested"):
            folder: Path = tmp_path / "annotations" / font / piece
            folder.mkdir(parents=True)
            (folder / "page-1.npz").touch()
    return tmp_path


def _split(*, root: Path, parts: dict[str, list[str]]) -> Path:
    path: Path = root / "split.json"
    path.write_text(json.dumps(parts), encoding="utf-8")
    return path


def test_only_the_pieces_of_the_part_in_the_fonts_not_left_out(root: Path) -> None:
    split: Path = _split(
        root=root, parts={"train": ["learned"], "val": ["checked"], "test": ["tested"]}
    )
    pages: list[Path] = find_pages(
        sources=[root / "annotations"],
        excluded_fonts=["Petaluma"],
        pieces=split_part(split=split, part="train"),
    )
    assert [(path.parent.parent.name, path.parent.name) for path in pages] == [
        ("Leland", "learned")
    ]


def test_a_piece_without_pages_is_refused(root: Path) -> None:
    split: Path = _split(root=root, parts={"train": ["learned", "absent"], "val": [], "test": []})
    with pytest.raises(ValueError, match="absent"):
        find_pages(
            sources=[root / "annotations"],
            excluded_fonts=[],
            pieces=split_part(split=split, part="train"),
        )


def test_a_piece_in_two_parts_is_refused(root: Path) -> None:
    split: Path = _split(root=root, parts={"train": ["learned"], "val": [], "test": ["learned"]})
    with pytest.raises(ValueError, match="learned"):
        split_part(split=split, part="train")


def test_the_split_of_the_project_names_each_piece_once() -> None:
    split: Path = SPLIT
    train: frozenset[str] = split_part(split=split, part="train")
    val: frozenset[str] = split_part(split=split, part="val")
    test: frozenset[str] = split_part(split=split, part="test")
    assert (len(train), len(val), len(test)) == (26, 28, 19)


def test_labels_of_other_layers_are_refused() -> None:
    with tempfile.TemporaryDirectory() as folder:
        path: Path = Path(folder) / "page-1.npz"
        old: list[str] = [layer.value for layer in Layer if layer is not Layer.DYNAMIC]
        np.savez_compressed(
            path,
            layers=np.zeros((len(old), 4, 4), dtype=bool),
            ignore=np.zeros((4, 4), dtype=bool),
            heads=np.zeros((0, 2), dtype=np.float32),
            layer_names=np.array(old),
        )
        with pytest.raises(ValueError, match="other layers"):
            load_page(path=path)
