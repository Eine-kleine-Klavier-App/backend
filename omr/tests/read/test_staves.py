"""The staves of a page drawn here."""

from omr.read.staves import Staff, find_staves
from tests.read.drawn_page import drawn_page


def test_the_staff_is_found_where_its_lines_are_drawn() -> None:
    staves: list[Staff] = find_staves(image=drawn_page())

    assert staves == [Staff(lines=(100.5, 120.5, 140.5, 160.5, 180.5), left=50, right=750)]
