"""Train the network that names pieces, on the pieces of annotated pages."""

import argparse
import random
import sys
from collections.abc import Sequence
from functools import partial
from multiprocessing import Pool
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np
import torch
from numpy.typing import NDArray
from torch import Tensor, nn

from omr.dataset.pages import find_pages
from omr.read.kinds import Kind
from omr.train.checkpoints import check_loss, save_checkpoint
from omr.train.models import SignNet
from omr.train.samples import Sample, page_samples

_LOG_EVERY: int = 100
_SAVE_EVERY: int = 1000
# how crops are bent while learning: shifted, a little resized, and part of the piece rubbed out
_SHIFT: int = 4
_RESIZE: float = 0.05
_TORN_SHARE: float = 0.5


def _cut_samples(
    *, pages: Sequence[Path], per_kind: int, workers: int, seed: int
) -> tuple[Tensor, Tensor]:
    """The crops of all pages and their kinds, at most ``per_kind`` of each, picked at random."""
    kinds: list[Kind] = list(Kind)
    kept: list[list[NDArray[np.uint8]]] = [[] for _ in kinds]
    seen: list[int] = [0 for _ in kinds]
    rng: random.Random = random.Random(seed)
    with Pool(workers, initializer=cv2.setNumThreads, initargs=(1,)) as pool:
        page_lists = pool.imap(partial(_page, seed=seed), pages, chunksize=2)
        for number, samples in enumerate(page_lists, start=1):
            for sample in samples:
                index: int = kinds.index(sample.kind)
                seen[index] += 1
                # every crop of a kind has the same chance to stay
                if len(kept[index]) < per_kind:
                    kept[index].append(sample.crop)
                    continue
                place: int = rng.randrange(seen[index])
                if place < per_kind:
                    kept[index][place] = sample.crop
            if number % 100 == 0 or number == len(pages):
                print(f"cut {number}/{len(pages)} pages", file=sys.stderr, flush=True)

    for kind, count, crops in zip(kinds, seen, kept, strict=True):
        print(f"  {kind:14s} found {count:7d}  kept {len(crops):6d}", file=sys.stderr, flush=True)
    labels: list[int] = [index for index, crops in enumerate(kept) for _ in crops]
    stacked: NDArray[np.uint8] = np.stack([crop for crops in kept for crop in crops])
    return torch.from_numpy(stacked), torch.tensor(labels)


def _page(path: Path, *, seed: int) -> list[Sample]:
    return page_samples(path=path, seed=seed)


def _bend(*, crops: Tensor, generator: torch.Generator) -> Tensor:
    """Shift and resize each crop, and rub a patch out of the paint of half of them."""
    count: int
    height: int
    width: int
    count, _, height, width = crops.shape
    random_values: Tensor = torch.rand((count, 8), generator=generator).to(crops.device)

    matrix: Tensor = torch.zeros((count, 2, 3), device=crops.device)
    scale: Tensor = 1 + _RESIZE * (2 * random_values[:, 0] - 1)
    matrix[:, 0, 0] = scale
    matrix[:, 1, 1] = scale
    matrix[:, 0, 2] = _SHIFT * 2 / width * (2 * random_values[:, 1] - 1)
    matrix[:, 1, 2] = _SHIFT * 2 / height * (2 * random_values[:, 2] - 1)
    grid: Tensor = nn.functional.affine_grid(matrix, list(crops.shape), align_corners=False)
    bent: Tensor = nn.functional.grid_sample(crops, grid, align_corners=False)

    # the network of pixels tears its paint while the page's ink stays whole: only the second
    # plane loses a patch, somewhere on the piece
    paint: Tensor = bent[:, 1] > 0.5
    rows: Tensor = torch.arange(height, device=crops.device)
    columns: Tensor = torch.arange(width, device=crops.device)
    tops: Tensor = torch.where(paint.any(dim=2), rows, height).amin(dim=1)
    bottoms: Tensor = torch.where(paint.any(dim=2), rows, -1).amax(dim=1) + 1
    lefts: Tensor = torch.where(paint.any(dim=1), columns, width).amin(dim=1)
    rights: Tensor = torch.where(paint.any(dim=1), columns, -1).amax(dim=1) + 1
    tall: Tensor = (bottoms - tops).clamp(min=1)
    wide: Tensor = (rights - lefts).clamp(min=1)
    patch_tall: Tensor = tall * (0.15 + 0.35 * random_values[:, 3])
    patch_wide: Tensor = wide * (0.25 + 0.75 * random_values[:, 4])
    patch_top: Tensor = tops + (tall - patch_tall) * random_values[:, 5]
    patch_left: Tensor = lefts + (wide - patch_wide) * random_values[:, 6]
    torn: Tensor = random_values[:, 7] < _TORN_SHARE
    in_rows: Tensor = (rows >= patch_top[:, None]) & (rows < (patch_top + patch_tall)[:, None])
    in_columns: Tensor = (columns >= patch_left[:, None]) & (
        columns < (patch_left + patch_wide)[:, None]
    )
    patch: Tensor = torn[:, None, None] & in_rows[:, :, None] & in_columns[:, None, :]
    bent[:, 1] = torch.where(patch, 0.0, bent[:, 1])
    return bent


def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", type=Path, help="new folder for the weights and the log")
    parser.add_argument("sources", type=Path, nargs="+", help="page-N.npz files or folders")
    parser.add_argument("--exclude-font", action="append", default=[], help="font held out")
    parser.add_argument("--steps", type=int, required=True, help="number of batches")
    parser.add_argument("--batch", type=int, default=128, help="crops in a batch")
    parser.add_argument("--learning-rate", type=float, default=1e-3)
    parser.add_argument("--per-kind", type=int, default=4000, help="most crops kept of one kind")
    parser.add_argument("--workers", type=int, default=4, help="processes that read pages")
    parser.add_argument("--seed", type=int, default=0)
    args: argparse.Namespace = parser.parse_args()

    if args.output_dir.exists():
        parser.error(f"The output directory {args.output_dir} already exists.")
    try:
        pages: list[Path] = find_pages(sources=args.sources, excluded_fonts=args.exclude_font)
    except ValueError as error:
        parser.error(str(error))

    crops: Tensor
    labels: Tensor
    crops, labels = _cut_samples(
        pages=pages, per_kind=args.per_kind, workers=args.workers, seed=args.seed
    )
    args.output_dir.mkdir(parents=True)

    torch.manual_seed(args.seed)
    generator: torch.Generator = torch.Generator().manual_seed(args.seed)
    device: torch.device = torch.device(
        "cuda"
        if torch.cuda.is_available()
        else "mps"
        if torch.backends.mps.is_available()
        else "cpu"
    )
    net: SignNet = SignNet(kinds=len(Kind)).to(device)
    optimizer: torch.optim.AdamW = torch.optim.AdamW(net.parameters(), lr=args.learning_rate)
    schedule: torch.optim.lr_scheduler.CosineAnnealingLR = (
        torch.optim.lr_scheduler.CosineAnnealingLR(
            optimizer, T_max=args.steps, eta_min=args.learning_rate / 20
        )
    )
    # a kind is drawn equally often however many crops it has
    weights: Tensor = 1.0 / torch.bincount(labels, minlength=len(Kind))[labels].double()
    print(f"{len(labels)} crops, {args.steps} steps on {device}", file=sys.stderr, flush=True)

    log: list[dict[str, float]] = []
    losses: list[float] = []
    right: int = 0
    named: int = 0
    started: float = perf_counter()
    for step in range(1, args.steps + 1):
        chosen: Tensor = torch.multinomial(weights, args.batch, generator=generator)
        batch: Tensor = _bend(crops=crops[chosen].to(device).float() / 255, generator=generator)
        wanted: Tensor = labels[chosen].to(device)
        logits: Tensor = net(batch)
        loss: Tensor = nn.functional.cross_entropy(logits, wanted)
        optimizer.zero_grad(set_to_none=True)
        loss.backward()  # type: ignore[no-untyped-call]
        optimizer.step()
        schedule.step()
        losses.append(float(loss.detach()))
        right += int((logits.argmax(dim=1) == wanted).sum())
        named += len(wanted)

        if step == 1 or step % _LOG_EVERY == 0 or step == args.steps:
            seconds: float = perf_counter() - started
            mean: float = sum(losses) / len(losses)
            share: float = right / named
            losses.clear()
            right = named = 0
            check_loss(mean=mean, step=step)
            log.append({"step": step, "loss": mean, "right": share, "seconds": seconds})
            print(
                f"step {step}/{args.steps}: loss={mean:.4f} right={share:.4f} {seconds:.0f}s",
                flush=True,
            )
        if step % _SAVE_EVERY == 0 or step == args.steps:
            save_checkpoint(
                folder=args.output_dir,
                checkpoint={
                    "state_dict": {name: value.cpu() for name, value in net.state_dict().items()},
                    "kinds": [kind.value for kind in Kind],
                    "tuplets": True,
                    "step": step,
                },
                log={
                    "pages": [str(page) for page in pages],
                    "arguments": {name: str(value) for name, value in vars(args).items()},
                    "crops": torch.bincount(labels, minlength=len(Kind)).tolist(),
                    "log": log,
                },
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
