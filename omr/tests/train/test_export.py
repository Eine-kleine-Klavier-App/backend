from pathlib import Path

import numpy as np
import pytest
import torch
from numpy.typing import NDArray

from omr.read.kinds import Kind
from omr.read.layers import Layer
from omr.read.networks import CROP_HEIGHT, CROP_WIDTH, CROPS, INK, Networks, load_networks
from omr.read.page import SIDE_DIVISOR
from omr.train.export import export
from omr.train.models import SignNet, SymbolNet


def _exported(*, folder: Path, layers: list[str]) -> tuple[SymbolNet, SignNet, Networks]:
    torch.manual_seed(0)
    pixels: SymbolNet = SymbolNet(width=8).eval()
    signs: SignNet = SignNet(kinds=len(Kind)).eval()
    torch.save({"width": 8, "layers": layers, "state_dict": pixels.state_dict()}, folder / "p.pt")
    torch.save(
        {
            "kinds": [kind.value for kind in Kind],
            "tuplets": True,
            "temperature": 2.0,
            "state_dict": signs.state_dict(),
        },
        folder / "s.pt",
    )
    export(network="pixels", checkpoint=folder / "p.pt", output=folder / "p.onnx")
    export(network="signs", checkpoint=folder / "s.pt", output=folder / "s.onnx")
    return (
        pixels,
        signs,
        load_networks(pixel_model=folder / "p.onnx", classifier=folder / "s.onnx"),
    )


def test_the_exported_networks_answer_as_the_trained_ones_on_any_page_size(
    tmp_path: Path,
) -> None:
    pixels: SymbolNet
    signs: SignNet
    networks: Networks
    pixels, signs, networks = _exported(folder=tmp_path, layers=[layer.value for layer in Layer])
    page: NDArray[np.float32] = np.random.default_rng(0).random(
        (1, 1, 5 * SIDE_DIVISOR, 7 * SIDE_DIVISOR), dtype=np.float32
    )
    crops: NDArray[np.float32] = np.random.default_rng(1).random(
        (3, 2, CROP_HEIGHT, CROP_WIDTH), dtype=np.float32
    )

    with torch.inference_mode():
        assert np.allclose(
            networks.pixels.run(None, {INK: page})[0],
            pixels(torch.from_numpy(page)).numpy(),
            atol=1e-4,
        )
        assert np.allclose(
            networks.classifier.run(None, {CROPS: crops})[0],
            signs(torch.from_numpy(crops)).numpy(),
            atol=1e-4,
        )
    assert networks.temperature == 2.0
    assert networks.tuplets


def test_a_pixel_network_of_other_layers_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="other layers"):
        _exported(folder=tmp_path, layers=["notehead"])
