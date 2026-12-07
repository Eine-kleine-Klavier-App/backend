"""What the trainings of the two networks share: the loss checked as a number, and the weights and
the log saved so that a stopped run keeps the last whole checkpoint."""

import json
import math
from pathlib import Path
from typing import Any

import torch


def check_loss(*, mean: float, step: int) -> None:
    """Raises ``ValueError`` when the mean loss is not a number: the run went wrong."""
    if math.isnan(mean):
        raise ValueError(f"The loss is not a number at step {step}.")


def save_checkpoint(*, folder: Path, checkpoint: dict[str, Any], log: dict[str, Any]) -> None:
    """``net.pt`` and ``log.json`` in ``folder``; the weights are written beside and renamed."""
    partial: Path = folder / "net.pt.partial"
    torch.save(checkpoint, partial)
    partial.replace(folder / "net.pt")
    (folder / "log.json").write_text(json.dumps(log, indent=2) + "\n", encoding="utf-8")
