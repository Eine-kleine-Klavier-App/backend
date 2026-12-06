"""The labels of hand-made pages: a rest drawn for two voices and one not drawn, and grace heads."""

import xml.etree.ElementTree as ET

from omr.dataset.labels.build_annotations import PageLabels, label_chord, label_rests
from omr.dataset.labels.formats import AnnotationIssue
from omr.dataset.labels.score_notes import read_chords
from omr.dataset.labels.svg_page import Box, SvgPage, SymbolClass
from omr.read.kinds import Kind
from tests.dataset.labels.measures import TWO_VOICES

# a grace note, which the file gives no time, and a quarter note after it
_GRACE: str = """
<measure number="1">
  <note default-x="10" default-y="-5"><grace/><pitch><step>D</step><octave>5</octave></pitch>
    <voice>1</voice><type>eighth</type><staff>1</staff></note>
  <note default-x="30" default-y="-5"><pitch><step>C</step><octave>5</octave></pitch>
    <duration>1</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>
</measure>
"""


def test_a_rest_drawn_for_two_voices_and_one_not_drawn() -> None:
    page: SvgPage = SvgPage(
        view_box=Box(left=0, top=0, right=200, bottom=200),
        units_per_inch=100,
        symbols={SymbolClass.REST: {Box(left=28, top=116, right=34, bottom=124): 7}},
        shapes=[],
        signs=[],
        tuplet_digits={},
        fingering_digits={},
        slashes=set(),
    )
    labels: PageLabels = PageLabels()
    issues: list[AnnotationIssue] = []
    label_rests(
        measure=ET.fromstring(TWO_VOICES),
        divisions=1,
        measure_number="1",
        page=page,
        labels=labels,
        measure_origin=(0, 100),
        scale=1,
        issues=issues,
    )
    assert [
        (rest["voice"], rest["onset"], rest["rest_id"], rest["printed"]) for rest in labels.rests
    ] == [("1", "1", 7, True), ("2", "0", None, False), ("2", "1", 7, True)]
    assert issues == []


def test_the_head_of_a_grace_note_is_named_apart() -> None:
    grace: Box = Box(left=10, top=100, right=16, bottom=110)
    quarter: Box = Box(left=30, top=100, right=36, bottom=110)
    page: SvgPage = SvgPage(
        view_box=Box(left=0, top=0, right=200, bottom=200),
        units_per_inch=100,
        symbols={SymbolClass.NOTEHEAD: {grace: 0, quarter: 1}, SymbolClass.STEM: {}},
        shapes=[],
        signs=[],
        tuplet_digits={},
        fingering_digits={},
        slashes=set(),
    )
    labels: PageLabels = PageLabels()
    for chord in read_chords(measure=ET.fromstring(_GRACE), divisions=1):
        label_chord(
            chord=chord,
            page=page,
            labels=labels,
            measure="1",
            measure_origin=(0, 100),
            scale=1,
            issues=[],
        )
    assert labels.head_kinds == {0: {Kind.HEAD_GRACE}, 1: {Kind.HEAD_BLACK}}
