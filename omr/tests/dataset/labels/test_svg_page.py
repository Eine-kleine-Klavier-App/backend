"""The marks of the layers of a hand-made SVG page."""

import tempfile
from pathlib import Path

from omr.dataset.labels.svg_page import Box, SvgPage, read_svg_page
from omr.read.layers import Layer

# a dynamic drawn as a glyph, a hairpin and the slash of a grace note drawn as strokes
_MARKS: str = """<svg xmlns="http://www.w3.org/2000/svg" width="210mm" viewBox="0 0 2100 2970">
  <path class="Dynamic" d="M10,10 L20,10 L20,20 Z"/>
  <polyline class="HairpinSegment" stroke-width="2" points="40,10 90,5"/>
  <polyline class="StemSlash" stroke-width="2" points="100,30 110,20"/>
</svg>
"""


def test_each_mark_paints_its_layer_and_the_slash_is_a_sign() -> None:
    with tempfile.TemporaryDirectory() as folder:
        path: Path = Path(folder) / "score-1.svg"
        path.write_text(_MARKS, encoding="utf-8")
        page: SvgPage = read_svg_page(path=path)
    assert [shape.layer for shape in page.shapes] == [
        Layer.DYNAMIC,
        Layer.HAIRPIN,
        Layer.ARTICULATION,
    ]
    slash: Box = Box(left=99, top=19, right=111, bottom=31)
    assert page.signs == [
        (Layer.DYNAMIC, Box(left=10, top=10, right=20, bottom=20)),
        (Layer.ARTICULATION, slash),
    ]
    assert page.slashes == {slash}
