"""The two networks: the one that labels the pixels of a page, and the one that names a piece."""

from typing import cast

import torch
from torch import Tensor, nn

from omr.read.layers import OUTPUTS
from omr.read.networks import CROP_HEIGHT, CROP_WIDTH

_GROUPS: int = 8


def _convolutions(*, inputs: int, outputs: int) -> nn.Sequential:
    # group normalization, because it learns the same whatever the batch holds
    return nn.Sequential(
        nn.Conv2d(inputs, outputs, kernel_size=3, padding=1, bias=False),
        nn.GroupNorm(_GROUPS, outputs),
        nn.ReLU(inplace=True),
        nn.Conv2d(outputs, outputs, kernel_size=3, padding=1, bias=False),
        nn.GroupNorm(_GROUPS, outputs),
        nn.ReLU(inplace=True),
    )


class SymbolNet(nn.Module):
    """Halves the page four times to see far enough around each pixel, then brings it back,
    joining each level with what it had on the way down so thin lines keep their place.

    Takes a batch of grey pages as ink (0 paper, 1 black) and gives a logit per output and pixel.
    """

    def __init__(self, *, width: int) -> None:
        super().__init__()
        channels: list[int] = [width, 2 * width, 4 * width, 8 * width, 8 * width]
        self.down: nn.ModuleList = nn.ModuleList()
        inputs: int = 1
        for outputs in channels:
            self.down.append(_convolutions(inputs=inputs, outputs=outputs))
            inputs = outputs
        self.up: nn.ModuleList = nn.ModuleList()
        for outputs in reversed(channels[:-1]):
            self.up.append(_convolutions(inputs=inputs + outputs, outputs=outputs))
            inputs = outputs
        self.head: nn.Conv2d = nn.Conv2d(inputs, OUTPUTS, kernel_size=1)
        # almost every pixel is empty in almost every plane: start from "nothing here"
        nn.init.constant_(cast(Tensor, self.head.bias), -4.0)

    def forward(self, images: Tensor) -> Tensor:
        kept: list[Tensor] = []
        features: Tensor = images
        for level, block in enumerate(self.down):
            if level:
                features = nn.functional.max_pool2d(features, 2)
            features = block(features)
            kept.append(features)
        for block, across in zip(self.up, reversed(kept[:-1]), strict=True):
            features = nn.functional.interpolate(features, scale_factor=2.0, mode="nearest")
            features = block(torch.cat((features, across), dim=1))
        logits: Tensor = self.head(features)
        return logits


_CHANNELS: tuple[int, ...] = (32, 64, 128, 128)
_HIDDEN: int = 192


class SignNet(nn.Module):
    """Takes a batch of crops (ink and piece, 0..1) and gives a logit per kind.

    The crop is halved four times and then read whole, so where a sign sits in it still counts:
    a whole rest and a half rest differ only in that.
    """

    def __init__(self, *, kinds: int) -> None:
        super().__init__()
        layers: list[nn.Module] = []
        inputs: int = 2
        for outputs in _CHANNELS:
            layers.extend(
                (
                    nn.Conv2d(inputs, outputs, kernel_size=3, padding=1, bias=False),
                    nn.GroupNorm(_GROUPS, outputs),
                    nn.ReLU(inplace=True),
                    nn.MaxPool2d(2),
                )
            )
            inputs = outputs
        shrunk: int = 2 ** len(_CHANNELS)
        self.look: nn.Sequential = nn.Sequential(*layers)
        self.name_it: nn.Sequential = nn.Sequential(
            nn.Flatten(),
            nn.Linear(inputs * (CROP_HEIGHT // shrunk) * (CROP_WIDTH // shrunk), _HIDDEN),
            nn.ReLU(inplace=True),
            nn.Dropout(0.2),
            nn.Linear(_HIDDEN, kinds),
        )

    def forward(self, crops: Tensor) -> Tensor:
        logits: Tensor = self.name_it(self.look(crops))
        return logits
