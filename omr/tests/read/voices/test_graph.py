"""The graph of the voices: its nodes, the voices each measure needs and the edges between nodes."""

from collections.abc import Sequence
from fractions import Fraction

from omr.read.voices.graph import VoiceGraph, graph_of
from omr.read.voices.strands import MeasureInput, Strand, input_of_measure
from tests.read.voices.build import one_chord


def _measure(*, strands: Sequence[Strand]) -> MeasureInput:
    return input_of_measure(
        strands=strands,
        starts=[strand.start for strand in strands],
        rests=[],
        ties=[],
        ties_out=[],
        length=Fraction(4),
    )


def test_two_voices_of_one_staff_are_two_nodes_of_the_measure() -> None:
    graph: VoiceGraph = graph_of(
        measures=[
            _measure(
                strands=[
                    one_chord(note=0, start=0, end=4, pitch=72, up=True),
                    one_chord(note=1, start=0, end=4, pitch=60, up=False),
                ]
            )
        ]
    )

    assert len(graph.nodes) == 2
    assert graph.in_measure == [[0, 1]]
    assert graph.need == [2]
    assert graph.edge_of == {}
    assert graph.labels(voice_of_node=[0, 1]) == [[0, 1]]


def test_a_node_goes_on_to_the_node_of_the_next_measure() -> None:
    graph: VoiceGraph = graph_of(
        measures=[
            _measure(strands=[one_chord(note=0, start=0, end=4, pitch=72, up=True)]),
            _measure(strands=[one_chord(note=0, start=0, end=4, pitch=74, up=True)]),
        ]
    )

    assert graph.nodes[1].start == Fraction(4)
    assert graph.need == [1, 1]
    assert graph.edge_of == {(0, 1): 0}
