"""A page drawn here, brought to the network's scale."""

import numpy as np
import pytest

from omr.read.page import PAGE_SPACING, SIDE_DIVISOR, PageImage, prepare_page
from tests.read.drawn_page import drawn_page


def test_the_page_is_scaled_to_the_spacing_of_the_network() -> None:
    page: PageImage = prepare_page(grey=drawn_page())

    assert page.scale == (0.8, 0.8)
    assert page.ink.shape[0] % SIDE_DIVISOR == 0
    assert page.ink.shape[1] % SIDE_DIVISOR == 0
    assert [staff.spacing for staff in page.staves] == [PAGE_SPACING]


def test_a_page_without_staves_is_refused() -> None:
    with pytest.raises(ValueError, match="No staves"):
        prepare_page(grey=np.full((600, 800), 255, dtype=np.uint8))


def test_a_page_of_tiny_staves_is_refused() -> None:
    with pytest.raises(ValueError, match="too small"):
        prepare_page(grey=drawn_page(spacing=4, thickness=1))
