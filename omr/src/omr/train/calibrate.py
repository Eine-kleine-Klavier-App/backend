"""Fit the temperature of the classifier, so that the chances it hands on are as often right as
they say. The marks are those the network of pixels cuts on pages of the check pieces; each
piece of music is also judged by a temperature fitted without it. The network's file is written
anew with the temperature in its metadata."""

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import onnx
import torch
from numpy.typing import NDArray
from torch import Tensor

from omr.dataset.pages import (
    SPLIT,
    LabelledPage,
    Sign,
    find_pages,
    load_page,
    match_signs,
    read_signs,
    split_part,
)
from omr.dataset.recognized_cache import read_page
from omr.read.kinds import Kind
from omr.read.layers import Layer
from omr.read.networks import Networks, load_networks, scores_of
from omr.read.recognized import RecognizedPage

# how far a notehead mark may lie from a labelled head that has no kind, in pixels
_UNNAMED_HEAD: float = 6.0
_SURE: float = 0.99
_TEMPERATURES: NDArray[np.float64] = np.exp(np.linspace(np.log(0.3), np.log(15), 160))


def _loss(*, scores: Tensor, wanted: Tensor, temperature: float) -> float:
    return float(torch.nn.functional.cross_entropy(scores / temperature, wanted))


def _fit(*, scores: Tensor, wanted: Tensor) -> float:
    return float(
        min(_TEMPERATURES, key=lambda t: _loss(scores=scores, wanted=wanted, temperature=t))
    )


def _sure_and_wrong(*, scores: Tensor, wanted: Tensor, temperature: float) -> int:
    chances: Tensor = torch.softmax(scores / temperature, dim=1)
    top: Tensor = chances.max(dim=1).values
    return int(((chances.argmax(dim=1) != wanted) & (top >= _SURE)).sum())


def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path, nargs="+", help="page-N.npz files or folders")
    parser.add_argument("--pixel-model", type=Path, required=True, help="net.onnx of the pixels")
    parser.add_argument("--classifier", type=Path, required=True, help="net.onnx of the signs")
    parser.add_argument("--output", type=Path, required=True, help="the signs' new .onnx file")
    parser.add_argument("--split", type=Path, default=SPLIT)
    parser.add_argument("--cache", type=Path, help="folder that keeps recognized pages")
    args: argparse.Namespace = parser.parse_args()
    if args.output.exists():
        parser.error(f"The output {args.output} already exists.")
    try:
        pages: list[Path] = find_pages(
            sources=args.sources,
            excluded_fonts=(),
            pieces=split_part(split=args.split, part="val"),
        )
        networks: Networks = load_networks(pixel_model=args.pixel_model, classifier=args.classifier)
    except ValueError as error:
        parser.error(str(error))

    # every mark as the scores of all kinds, those its layer cannot be left out, and what it is
    kinds: list[Kind] = list(Kind)
    rows: list[Tensor] = []
    wanted: list[int] = []
    music: list[str] = []
    for number, path in enumerate(pages, start=1):
        page: LabelledPage = load_page(path=path)
        signs: list[Sign] = read_signs(path=path, page=page)
        found: RecognizedPage = read_page(path=path, networks=networks, cache=args.cache)
        for mark, match, (allowed, scores) in zip(
            found.marks,
            match_signs(marks=found.marks, signs=signs),
            scores_of(
                classifier=networks.classifier,
                ink=found.image.ink,
                marks=found.marks,
            ),
            strict=True,
        ):
            if match is None:
                # a part of a sign, and a head the labels do not name, are neither right nor wrong
                part: bool = any(
                    sign.layer is mark.layer
                    and min(mark.left + mark.width, sign.box[2]) > max(mark.left, sign.box[0])
                    and min(mark.top + mark.height, sign.box[3]) > max(mark.top, sign.box[1])
                    for sign in signs
                )
                unnamed: bool = (
                    mark.layer is Layer.NOTEHEAD
                    and len(page.heads) > 0
                    and float(
                        np.hypot(
                            page.heads[:, 0] - (mark.left + mark.width / 2),
                            page.heads[:, 1] - (mark.top + mark.height / 2),
                        ).min()
                    )
                    <= _UNNAMED_HEAD
                )
                if part or unnamed:
                    continue
            kind: Kind = Kind.NONE if match is None else signs[match].kind
            if kind not in allowed:
                continue
            row: Tensor = torch.full((len(kinds),), -1e9)
            row[[kinds.index(each) for each in allowed]] = torch.from_numpy(scores)
            rows.append(row)
            wanted.append(kinds.index(kind))
            music.append(path.parent.name)
        if number % 50 == 0 or number == len(pages):
            print(f"read {number} of {len(pages)} pages", flush=True)

    scores_all: Tensor = torch.stack(rows)
    wanted_all: Tensor = torch.tensor(wanted)
    names: Sequence[str] = sorted(set(music))
    before: int = 0
    after: int = 0
    losses: list[tuple[float, float]] = []
    for name in names:
        own: Tensor = torch.tensor([piece == name for piece in music])
        temperature: float = _fit(scores=scores_all[~own], wanted=wanted_all[~own])
        before += _sure_and_wrong(scores=scores_all[own], wanted=wanted_all[own], temperature=1)
        after += _sure_and_wrong(
            scores=scores_all[own], wanted=wanted_all[own], temperature=temperature
        )
        losses.append(
            (
                _loss(scores=scores_all[own], wanted=wanted_all[own], temperature=1),
                _loss(scores=scores_all[own], wanted=wanted_all[own], temperature=temperature),
            )
        )
        print(f"  {name[:50]:50s} temperature without it {temperature:.2f}")
    fitted: float = _fit(scores=scores_all, wanted=wanted_all)
    wrong: int = int((scores_all.argmax(dim=1) != wanted_all).sum())
    print(f"{len(wanted)} marks of {len(names)} pieces of music, {wrong} named wrong")
    print(f"each judged without itself: sure and wrong {before} -> {after},")
    print(
        f"  mean loss {sum(one for one, _ in losses) / len(losses):.4f}"
        f" -> {sum(two for _, two in losses) / len(losses):.4f}"
    )
    model: onnx.ModelProto = onnx.load(args.classifier)
    onnx.helper.set_model_props(
        model,
        {
            **{prop.key: prop.value for prop in model.metadata_props},
            "temperature": json.dumps(fitted),
        },
    )
    onnx.save(model, args.output)
    print(f"temperature {fitted:.2f}, written into {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
