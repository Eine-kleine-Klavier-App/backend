"""What the checks of labelled pages share: their flags, the networks, the pages of
each piece and the symbols of a page or a whole piece, from its labels or from the networks."""

import argparse
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from omr.dataset.labels.formats import ScoreAnnotations
from omr.dataset.pages import LabelledPage, find_pages, label_symbols, load_page
from omr.dataset.recognized_cache import read_page
from omr.read.networks import Networks, load_networks
from omr.read.piece import PieceReading, read_piece
from omr.read.symbols import PageSymbols, symbols_of


@dataclass(frozen=True, slots=True)
class LabelledPiece:
    """A labelled piece read as a whole: the labels of its pages, the pages, and their reading."""

    annotations: ScoreAnnotations
    pages: list[LabelledPage]
    reading: PieceReading


def add_page_flags(
    *, parser: argparse.ArgumentParser, sources_help: str = "page-N.npz files or folders"
) -> None:
    """The flags of a check of labelled pages: the pages, the networks that read them (without
    them the labels are read), the fonts left out, the cache and the output."""
    parser.add_argument("sources", type=Path, nargs="+", help=sources_help)
    parser.add_argument("--pixel-model", type=Path, help="net.onnx; without it the labels are read")
    parser.add_argument("--classifier", type=Path, help="calibrated.onnx, with --pixel-model")
    parser.add_argument("--exclude-font", action="append", default=[], help="font left out")
    parser.add_argument("--cache", type=Path, help="folder that keeps recognized pages")
    parser.add_argument("--output", type=Path, help="file for the numbers as JSON")


def pages_and_networks(
    *, parser: argparse.ArgumentParser, args: argparse.Namespace
) -> tuple[list[Path], Networks | None]:
    """The pages the flags name, and the networks that read them, or None when the labels are
    read. A wrong flag ends the program through ``parser``."""
    if bool(args.pixel_model) != bool(args.classifier):
        parser.error("--pixel-model and --classifier go together.")
    try:
        paths: list[Path] = find_pages(sources=args.sources, excluded_fonts=args.exclude_font)
        networks: Networks | None = (
            load_networks(pixel_model=args.pixel_model, classifier=args.classifier)
            if args.pixel_model
            else None
        )
    except ValueError as error:
        parser.error(str(error))
    return paths, networks


def pages_by_piece(*, paths: Sequence[Path]) -> dict[Path, list[Path]]:
    """The pages of each piece, by its folder, in the order of their numbers."""
    pieces: dict[Path, list[Path]] = {}
    for path in paths:
        pieces.setdefault(path.parent, []).append(path)
    return {
        folder: sorted(own, key=lambda item: int(item.stem.rpartition("-")[2]))
        for folder, own in pieces.items()
    }


def page_symbols(
    *, path: Path, page: LabelledPage, networks: Networks | None, cache: Path | None
) -> PageSymbols:
    """The symbols of a page: from its labels, or as the networks read them."""
    if networks is None:
        return label_symbols(path=path, page=page)
    return symbols_of(recognized=read_page(path=path, networks=networks, cache=cache))


def read_labelled_piece(
    *, folder: Path, paths: Sequence[Path], networks: Networks | None, cache: Path | None
) -> LabelledPiece:
    """The piece in ``folder``, its pages ``paths`` in order, read from its labels or by the
    networks."""
    pages: list[LabelledPage] = [load_page(path=path) for path in paths]
    return LabelledPiece(
        annotations=json.loads((folder / "annotations.json").read_text(encoding="utf-8")),
        pages=pages,
        reading=read_piece(
            pages=[
                page_symbols(path=path, page=page, networks=networks, cache=cache)
                for path, page in zip(paths, pages, strict=True)
            ]
        ),
    )
