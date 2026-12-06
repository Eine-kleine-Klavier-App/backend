"""The kinds the glyphs are named by."""

from omr.dataset.labels.glyphs import GLYPH_KINDS
from omr.read.kinds import LAYER_KINDS, Kind


def test_every_glyph_names_a_kind_of_some_layer() -> None:
    named: set[Kind] = {kind for kinds in LAYER_KINDS.values() for kind in kinds}
    assert set(GLYPH_KINDS.values()) <= named
    assert GLYPH_KINDS[0xE52D] is Kind.DYNAMIC_MF
    assert GLYPH_KINDS[0xE539] is Kind.DYNAMIC_OTHER
