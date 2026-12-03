"""A page drawn for the tests of reading."""

import numpy as np
from numpy.typing import NDArray


def drawn_page(*, height: int = 600, spacing: int = 20, thickness: int = 2) -> NDArray[np.uint8]:
    """A white page with one staff, its top line at y 100, from x 50 to 750."""
    grey: NDArray[np.uint8] = np.full((height, 800), 255, dtype=np.uint8)
    for line in range(5):
        top: int = 100 + spacing * line
        grey[top : top + thickness, 50:750] = 0
    return grey
