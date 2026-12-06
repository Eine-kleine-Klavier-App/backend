"""Pixel labels of a page: a layer per kind of symbol, drawn from the shapes of its SVG."""

from pathlib import Path

import cv2
import numpy as np
from numpy.typing import NDArray

from omr.dataset.labels.svg_page import SvgPage, SymbolClass
from omr.read.layers import Layer

# each shape is drawn this many times finer and averaged down, so a pixel counts when half covered
_SUPERSAMPLING: int = 4
_SUBPIXEL_BITS: int = 4
_INK_BELOW: int = 128
# the layers that hold dashed lines: their SVG shapes are drawn through the gaps
_DASHED_LAYERS: tuple[Layer, ...] = (Layer.OCTAVE_LINE, Layer.OTHER)


def write_masks(
    *, path: Path, page: SvgPage, image: NDArray[np.uint8], x_scale: float, y_scale: float
) -> None:
    """Save the page's layers, the ink no layer explains and the notehead centres.

    ``image`` is the rendered page in grey, ``x_scale`` and ``y_scale`` its pixels per SVG unit.
    The file holds ``layers`` (one boolean plane per name in ``layer_names``), ``ignore`` and
    ``heads`` (x and y in pixels).
    """
    height: int
    width: int
    height, width = image.shape
    layer_indexes: dict[Layer, int] = {layer: index for index, layer in enumerate(Layer)}
    layers: NDArray[np.bool_] = np.zeros((len(Layer), height, width), dtype=bool)
    origin: NDArray[np.float64] = np.array((page.view_box.left, page.view_box.top))
    scale: NDArray[np.float64] = np.array((x_scale, y_scale))
    for shape in page.shapes:
        contours: list[NDArray[np.float64]] = [
            (np.array(contour) - origin) * scale for contour in shape.contours
        ]
        points: NDArray[np.float64] = np.vstack(contours)
        left: int = max(0, int(np.floor(points[:, 0].min())) - 1)
        top: int = max(0, int(np.floor(points[:, 1].min())) - 1)
        right: int = min(width, int(np.ceil(points[:, 0].max())) + 1)
        bottom: int = min(height, int(np.ceil(points[:, 1].max())) + 1)
        if right <= left or bottom <= top:
            continue

        size: tuple[int, int] = ((bottom - top) * _SUPERSAMPLING, (right - left) * _SUPERSAMPLING)
        # OpenCV counts from pixel centres, in fractions of 2 ** _SUBPIXEL_BITS
        step: int = 1 << _SUBPIXEL_BITS
        fixed: list[NDArray[np.int32]] = [
            np.round((contour - (left, top)) * _SUPERSAMPLING * step - step / 2).astype(np.int32)
            for contour in contours
        ]
        canvas: NDArray[np.uint8] = np.zeros(size, dtype=np.uint8)
        if shape.even_odd or len(fixed) == 1:
            cv2.fillPoly(canvas, fixed, 255, cv2.LINE_8, _SUBPIXEL_BITS)
        else:
            # the nonzero rule, which OpenCV has not got: count how each contour turns
            winding: NDArray[np.int16] = np.zeros(size, dtype=np.int16)
            for contour, corners in zip(contours, fixed, strict=True):
                inside: NDArray[np.uint8] = np.zeros(size, dtype=np.uint8)
                cv2.fillPoly(inside, [corners], 1, cv2.LINE_8, _SUBPIXEL_BITS)
                xs: NDArray[np.float64] = contour[:, 0]
                ys: NDArray[np.float64] = contour[:, 1]
                turn: int = int(np.sign(xs @ np.roll(ys, -1) - ys @ np.roll(xs, -1)))
                winding += turn * inside.astype(np.int16)
            canvas[winding != 0] = 255
        covered: NDArray[np.uint8] = cv2.resize(
            canvas, (right - left, bottom - top), interpolation=cv2.INTER_AREA
        ).astype(np.uint8)
        layers[layer_indexes[shape.layer], top:bottom, left:right] |= covered >= 128

    for layer in _DASHED_LAYERS:
        layers[layer_indexes[layer]] &= image < _INK_BELOW

    # ink the SVG says nothing about, such as an embedded picture, is not to be learned as paper;
    # a pixel next to a layer is only the edge of its antialiasing
    labelled: NDArray[np.uint8] = cv2.dilate(
        layers.any(axis=0).astype(np.uint8), np.ones((3, 3), dtype=np.uint8)
    ).astype(np.uint8)
    ignore: NDArray[np.bool_] = (image < _INK_BELOW) & (labelled == 0)
    heads: NDArray[np.float32] = np.array(
        [
            (
                ((box.left + box.right) / 2 - page.view_box.left) * x_scale,
                (box.center_y - page.view_box.top) * y_scale,
            )
            for box in page.symbols[SymbolClass.NOTEHEAD]
        ],
        dtype=np.float32,
    ).reshape(-1, 2)
    np.savez_compressed(
        path,
        layers=layers,
        ignore=ignore,
        heads=heads,
        layer_names=np.array([layer.value for layer in Layer]),
    )
