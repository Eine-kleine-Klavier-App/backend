"""Voices as paths in a graph: each strand of the piece is a node, a voice is the path through the
strands it holds, and an edge from a strand to a later one says the later goes on in the same voice
next."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from fractions import Fraction

import numpy as np
from numpy.typing import NDArray

from omr.read.voices.measure_voices import voice_count
from omr.read.voices.strands import MeasureInput, Strand

# how many measures ahead an edge reaches
_REACH: int = 4


@dataclass(frozen=True, slots=True)
class Node:
    """A strand of a measure, or stemless single chords of a staff that start and end together
    joined into one; ``places`` its strands in the measure, ``offset`` where the measure starts in
    the piece, in quarter notes."""

    measure: int
    places: tuple[int, ...]
    strand: Strand
    offset: Fraction

    @property
    def start(self) -> Fraction:
        return self.offset + self.strand.start

    @property
    def end(self) -> Fraction:
        return self.offset + self.strand.end


@dataclass(frozen=True, slots=True)
class VoiceGraph:
    """The graph of a piece: its nodes, by measure too, the edges each may go on by, and what binds
    nodes: ``slurred`` the earlier nodes a phrasing slur joins each node to, ``bound`` the edges a
    tie, a beam or a tuplet asks for; ``need`` the fewest voices of each measure, ``rests`` the
    printed rests of each measure and staff."""

    measures: list[MeasureInput]
    nodes: list[Node]
    in_measure: list[list[int]]
    need: list[int]
    rests: dict[tuple[int, int], list[tuple[Fraction, Fraction]]]
    slurred: list[set[int]]
    sources: NDArray[np.int64]
    targets: NDArray[np.int64]
    edge_of: dict[tuple[int, int], int]
    bound: NDArray[np.bool_]

    def labels(self, *, voice_of_node: Sequence[int]) -> list[list[int]]:
        """The voice of each strand of each measure."""
        voice_of_strand: list[list[int]] = [
            [-1] * len(measure.strands) for measure in self.measures
        ]
        for node, path in zip(self.nodes, voice_of_node, strict=True):
            for place in node.places:
                voice_of_strand[node.measure][place] = path
        return voice_of_strand


def graph_of(*, measures: Sequence[MeasureInput]) -> VoiceGraph:
    """The graph of the measures of a piece."""
    nodes: list[Node] = _nodes_of(measures=measures)
    in_measure: list[list[int]] = [[] for _ in measures]
    node_of: dict[tuple[int, int], int] = {}
    for number, node in enumerate(nodes):
        in_measure[node.measure].append(number)
        for place in node.places:
            node_of[(node.measure, place)] = number
    need: list[int] = [voice_count(strands=measure.strands) for measure in measures]
    rests: dict[tuple[int, int], list[tuple[Fraction, Fraction]]] = {}
    for index, measure in enumerate(measures):
        for _, staff, start, end, _ in measure.rests:
            rests.setdefault((index, staff), []).append((start, end))
    # the earlier nodes a phrasing slur joins each node to, and the edges a tie, a beam or a
    # tuplet asks for, in the measure or over the barline
    slurred: list[set[int]] = [set() for _ in nodes]
    bound: set[tuple[int, int]] = set()
    for index, measure in enumerate(measures):
        for one, other in measure.slurs:
            slurred[node_of[(index, other)]].add(node_of[(index, one)])
        for one, other in measure.ties:
            bound.add((node_of[(index, one)], node_of[(index, other)]))
        if index + 1 == len(measures):
            continue
        following: MeasureInput = measures[index + 1]
        for place in range(len(measure.strands)):
            slurs: frozenset[int] = measure.slurs_out[place]
            ties: frozenset[int] = measure.ties_out[place] | measure.bound_out[place]
            for other, strand in enumerate(following.strands):
                if slurs & frozenset(strand.notes):
                    slurred[node_of[(index + 1, other)]].add(node_of[(index, place)])
                if ties & frozenset(strand.notes):
                    bound.add((node_of[(index, place)], node_of[(index + 1, other)]))

    # the edges: to every node that starts once the node has ended, within the reach
    sources: list[int] = []
    targets: list[int] = []
    for number, node in enumerate(nodes):
        for index in range(max(0, node.measure - _REACH), node.measure + 1):
            for earlier in in_measure[index]:
                if earlier != number and nodes[earlier].end <= node.start:
                    sources.append(earlier)
                    targets.append(number)
    edge_of: dict[tuple[int, int], int] = {
        pair: number for number, pair in enumerate(zip(sources, targets, strict=True))
    }
    # a tie, a beam or a tuplet binds two nodes only where nothing else is bound to them
    outs: dict[int, int] = {}
    ins: dict[int, int] = {}
    for one, other in bound:
        outs[one] = outs.get(one, 0) + 1
        ins[other] = ins.get(other, 0) + 1
    bound_edges: NDArray[np.bool_] = np.zeros(len(sources), dtype=bool)
    for one, other in bound:
        if outs[one] == 1 and ins[other] == 1 and (one, other) in edge_of:
            bound_edges[edge_of[(one, other)]] = True
    return VoiceGraph(
        measures=list(measures),
        nodes=nodes,
        in_measure=in_measure,
        need=need,
        rests=rests,
        slurred=slurred,
        sources=np.array(sources, dtype=np.int64),
        targets=np.array(targets, dtype=np.int64),
        edge_of=edge_of,
        bound=bound_edges,
    )


def _nodes_of(*, measures: Sequence[MeasureInput]) -> list[Node]:
    """The nodes of the measures in the order they start, measure by measure."""
    nodes: list[Node] = []
    offset: Fraction = Fraction(0)
    for index, measure in enumerate(measures):
        joined: set[int] = set()
        for place, strand in enumerate(measure.strands):
            if place in joined:
                continue
            places: list[int] = [place]
            if strand.up is None and len(strand.chords) == 1:
                for other in range(place + 1, len(measure.strands)):
                    joinable: Strand = measure.strands[other]
                    if (
                        other not in joined
                        and joinable.up is None
                        and len(joinable.chords) == 1
                        and joinable.staff == strand.staff
                        and joinable.start == strand.start
                        and joinable.end == strand.end
                    ):
                        places.append(other)
            joined.update(places)
            nodes.append(
                Node(
                    measure=index,
                    places=tuple(places),
                    strand=strand
                    if len(places) == 1
                    else _joined(strands=[measure.strands[place] for place in places]),
                    offset=offset,
                )
            )
        offset += measure.length
    return nodes


def _joined(*, strands: Sequence[Strand]) -> Strand:
    """Stemless single chords of a staff that start and end together, as one chord."""
    chords = [strand.chords[0] for strand in strands]
    size: int = sum(chord.size for chord in chords)
    return Strand(
        staff=strands[0].staff,
        up=None,
        chords=[
            replace(
                chords[0],
                pitch=sum(chord.pitch * chord.size for chord in chords) / size,
                size=size,
                low=min(chord.low for chord in chords),
                high=max(chord.high for chord in chords),
            )
        ],
        notes=[note for strand in strands for note in strand.notes],
        alone=strands[0].alone,
    )
