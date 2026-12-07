"""Train the pixel-labelling network on annotated pages."""

import argparse
import hashlib
import shutil
import sys
from pathlib import Path
from time import perf_counter

import torch
from torch import Tensor, nn
from torch.utils.data import DataLoader

from omr.dataset.pages import SPLIT, find_pages, split_part
from omr.read.layers import OUTPUTS, Layer
from omr.train.checkpoints import check_loss, save_checkpoint
from omr.train.models import SymbolNet
from omr.train.pages import CropDataset

_CROPS_PER_PAGE: int = 32
_LOG_EVERY: int = 50
_SAVE_EVERY: int = 500
# these checkpoints are kept, for one of them to be picked on the check pieces
_KEEP_EVERY: int = 1000
# a pixel of a symbol counts this many times an empty one, or the small and rare are never drawn
_SYMBOL_WEIGHT: float = 10.0


def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", type=Path, help="new folder for the weights and the log")
    parser.add_argument("sources", type=Path, nargs="+", help="page-N.npz files or folders")
    parser.add_argument(
        "--split",
        type=Path,
        default=SPLIT,
        help="the pieces of each part; only those of train are learned from",
    )
    parser.add_argument(
        "--extra",
        type=Path,
        action="append",
        default=[],
        help="folder of made-up pages learned from as well",
    )
    parser.add_argument("--exclude-font", action="append", default=[], help="font held out")
    parser.add_argument(
        "--distort",
        action="store_true",
        help="thin or thicken, turn, slant and blur every crop a little",
    )
    parser.add_argument("--steps", type=int, required=True, help="number of batches")
    parser.add_argument("--batch", type=int, default=8, help="crops in a batch")
    parser.add_argument("--crop", type=int, default=384, help="side of a square crop")
    parser.add_argument("--width", type=int, default=24, help="channels of the first level")
    parser.add_argument("--learning-rate", type=float, default=1e-3)
    parser.add_argument("--workers", type=int, default=4, help="processes that read pages")
    parser.add_argument("--seed", type=int, default=0)
    args: argparse.Namespace = parser.parse_args()

    if args.output_dir.exists():
        parser.error(f"The output directory {args.output_dir} already exists.")
    try:
        pages: list[Path] = find_pages(
            sources=args.sources,
            excluded_fonts=args.exclude_font,
            pieces=split_part(split=args.split, part="train"),
        )
        if args.extra:
            made_up: list[Path] = find_pages(sources=args.extra, excluded_fonts=args.exclude_font)
            held: frozenset[str] = split_part(split=args.split, part="val") | split_part(
                split=args.split, part="test"
            )
            leaked: list[str] = sorted(held & {path.parent.name for path in made_up})
            if leaked:
                parser.error(f"--extra holds pieces kept for checking: {', '.join(leaked)}.")
            pages.extend(made_up)
    except ValueError as error:
        parser.error(str(error))
    args.output_dir.mkdir(parents=True)

    torch.manual_seed(args.seed)
    device: torch.device = torch.device(
        "cuda"
        if torch.cuda.is_available()
        else "mps"
        if torch.backends.mps.is_available()
        else "cpu"
    )
    net: SymbolNet = SymbolNet(width=args.width).to(device)
    optimizer: torch.optim.AdamW = torch.optim.AdamW(net.parameters(), lr=args.learning_rate)
    schedule: torch.optim.lr_scheduler.CosineAnnealingLR = (
        torch.optim.lr_scheduler.CosineAnnealingLR(
            optimizer, T_max=args.steps, eta_min=args.learning_rate / 20
        )
    )
    loader: DataLoader[tuple[Tensor, Tensor, Tensor]] = DataLoader(
        CropDataset(
            pages=pages,
            crop=args.crop,
            crops_per_page=_CROPS_PER_PAGE,
            seed=args.seed,
            distorted=args.distort,
        ),
        batch_size=args.batch,
        num_workers=args.workers,
    )
    print(f"{len(pages)} pages, {args.steps} steps on {device}", file=sys.stderr, flush=True)

    weights: Tensor = torch.full((OUTPUTS, 1, 1), _SYMBOL_WEIGHT, device=device)
    code: hashlib._Hash = hashlib.sha256(args.split.read_bytes())
    package: Path = Path(__file__).parents[1]
    for source in sorted(package.rglob("*.py")):
        # the same text on Windows and Mac gives the same digest
        code.update(source.read_bytes().replace(b"\r\n", b"\n"))
    log: list[dict[str, float]] = []
    losses: list[float] = []
    started: float = perf_counter()
    for step, batch in enumerate(loader, start=1):
        ink: Tensor
        targets: Tensor
        known: Tensor
        ink, targets, known = (part.to(device) for part in batch)
        logits: Tensor = net(ink)
        pixel_loss: Tensor = nn.functional.binary_cross_entropy_with_logits(
            logits, targets, reduction="none", pos_weight=weights
        )
        # per pixel alone, a thin or rare plane would hardly count: add how well each plane that
        # is present overlaps its target
        cross_entropy: Tensor = (pixel_loss * known).sum() / (known.sum() * OUTPUTS)
        predicted: Tensor = torch.sigmoid(logits) * known
        wanted: Tensor = targets * known
        overlap: Tensor = (predicted * wanted).sum(dim=(0, 2, 3))
        size: Tensor = predicted.sum(dim=(0, 2, 3)) + wanted.sum(dim=(0, 2, 3))
        present: Tensor = (wanted.sum(dim=(0, 2, 3)) > 0).float()
        dice: Tensor = ((1 - (2 * overlap + 1) / (size + 1)) * present).sum() / present.sum().clamp(
            min=1
        )
        loss: Tensor = cross_entropy + dice
        optimizer.zero_grad(set_to_none=True)
        loss.backward()  # type: ignore[no-untyped-call]
        optimizer.step()
        schedule.step()
        losses.append(float(loss.detach()))

        if step == 1 or step % _LOG_EVERY == 0 or step == args.steps:
            seconds: float = perf_counter() - started
            mean: float = sum(losses) / len(losses)
            losses.clear()
            check_loss(mean=mean, step=step)
            log.append({"step": step, "loss": mean, "seconds": seconds})
            print(f"step {step}/{args.steps}: loss={mean:.4f} {seconds:.0f}s", flush=True)
        if step % _SAVE_EVERY == 0 or step == args.steps:
            save_checkpoint(
                folder=args.output_dir,
                checkpoint={
                    "state_dict": {name: value.cpu() for name, value in net.state_dict().items()},
                    "width": args.width,
                    "layers": [layer.value for layer in Layer],
                    "step": step,
                },
                log={
                    "pages": [str(page) for page in pages],
                    "code": code.hexdigest(),
                    "arguments": {name: str(value) for name, value in vars(args).items()},
                    "log": log,
                },
            )
        if step % _KEEP_EVERY == 0 or step == args.steps:
            shutil.copyfile(args.output_dir / "net.pt", args.output_dir / f"step-{step}.pt")
        if step == args.steps:
            break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
