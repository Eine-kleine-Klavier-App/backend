"""Turn a trained network (``net.pt``) into the one ``.onnx`` file that reading runs. What loading
it checks goes into the file's metadata: the layers of the pixel network; the kinds of the
classifier, its temperature and whether it learned the digits of tuplets."""

import argparse
import json
from pathlib import Path
from typing import Any, Literal

import torch
from torch import nn

from omr.read.networks import CROP_HEIGHT, CROP_WIDTH, CROPS, INK
from omr.read.page import SIDE_DIVISOR
from omr.train.models import SignNet, SymbolNet

type Network = Literal["pixels", "signs"]


def export(*, network: Network, checkpoint: Path, output: Path) -> None:
    """Writes ``output`` from the weights of ``checkpoint``."""
    weights: dict[str, Any] = torch.load(checkpoint, weights_only=True)
    model: nn.Module
    sample: torch.Tensor
    name: str
    metadata: dict[str, Any]
    # one side or count stands for any: a page may have any size, a page any number of marks
    dynamic: dict[int, Any]
    if network == "pixels":
        model = SymbolNet(width=weights["width"])
        sample = torch.rand(1, 1, 4 * SIDE_DIVISOR, 3 * SIDE_DIVISOR)
        name = INK
        metadata = {"layers": weights["layers"]}
        dynamic = {2: torch.export.Dim.DYNAMIC, 3: torch.export.Dim.DYNAMIC}
    else:
        model = SignNet(kinds=len(weights["kinds"]))
        sample = torch.rand(2, 2, CROP_HEIGHT, CROP_WIDTH)
        name = CROPS
        metadata = {
            "kinds": weights["kinds"],
            # a classifier not calibrated yet has no temperature
            "temperature": float(weights.get("temperature", 1.0)),
            "tuplets": bool(weights["tuplets"]),
        }
        dynamic = {0: torch.export.Dim.DYNAMIC}
    model.load_state_dict(weights["state_dict"])
    model.eval()

    program: torch.onnx.ONNXProgram | None = torch.onnx.export(
        model,
        (sample,),
        input_names=[name],
        output_names=["logits"],
        dynamic_shapes=(dynamic,),
        dynamo=True,
    )
    if program is None:
        raise ValueError("The network could not be exported.")
    program.model.metadata_props.update({key: json.dumps(value) for key, value in metadata.items()})
    program.save(output, external_data=False)


def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("network", choices=("pixels", "signs"))
    parser.add_argument("checkpoint", type=Path, help="net.pt written by the training")
    parser.add_argument("output", type=Path, help="the .onnx file to write")
    args: argparse.Namespace = parser.parse_args()
    if args.output.exists():
        parser.error(f"The output {args.output} already exists.")
    export(network=args.network, checkpoint=args.checkpoint, output=args.output)
    print(f"written {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
