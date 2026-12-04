"""The cheapest voices of a graph. The voices of a whole piece are one choice of edges, each strand
with at most one edge in and one out, found exactly as an assignment of the strands that end to the
strands that go on.

An edge is priced from the voice it goes on: the leap, the staff, the stem and the length against
what the voice held last, the wait, the register of its recent chords; a silence on it that no
printed rest of the voice's staff covers is an unseen rest. The price is found again from the
voices found, until they stay. What depends on the whole answer (the voices of a measure beyond
the fewest it needs, staves no voice fills, rests no voice takes, crossings, a voice begun while
an end is left) is the full price, counted once the rests are placed, each rest in one voice: it
judges the small moves tried on the answer, measure by measure. The weights are learned from score
files (``omr.train.voice_graph``)."""

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from fractions import Fraction

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import linear_sum_assignment  # type: ignore[import-untyped]

from omr.read.voices.graph import Node, VoiceGraph
from omr.read.voices.held import HISTORY, History, VoiceEnd, end_of
from omr.read.voices.measure_voices import place_rests, unseen_rests
from omr.read.voices.strands import Chord, Strand

GRAPH_FEATURES: tuple[str, ...] = (
    "octaves of the leap from the voice's last chord",
    "the voice goes over to the other staff",
    "the stem turns from the voice's last chord, with another strand of the staff sounding",
    "the length differs from the voice's last chord, with another strand of the staff sounding",
    "octaves the chord's span differs from the voice's last",
    "the wait since the voice last sounded",
    "phrasing slurs that join the strand to another strand than the voice's last",
    "silences of a voice that no printed rest covers",
    "octaves between the strand and the voice's mean pitch over its recent measures",
    "a voice begins",
    "two voices sounding at once cross",
    "staves where no voice is filled to the end by what is printed",
    "voices of the measure beyond the fewest it needs",
    "printed rests no voice's silence takes",
    "how lately the latest end left fell silent, as a voice begins",
    "the voice goes over to the other staff, as seldom as it does, as it has grown",
)
# the weights the import reads with: the beam's learned weights, laid onto these features
WEIGHTS: tuple[float, ...] = (
    -0.094,
    -2.076,
    -0.915,
    -1.027,
    -0.391,
    -2.752,
    -0.452,
    -1.238,
    -0.715,
    -6.627,
    -0.435,
    -0.99,
    -0.834,
    -0.482,
    0.0,
    -0.91,
)
# the place of each feature in ``GRAPH_FEATURES``
_LEAP: int = 0
_STAFF: int = 1
_TURN: int = 2
_LENGTH: int = 3
_SPAN: int = 4
_WAIT: int = 5
_SLURS: int = 6
_GAP: int = 7
_REGISTER: int = 8
_BEGIN: int = 9
_CROSS: int = 10
_UNFILLED: int = 11
_EXTRA: int = 12
_HOMELESS: int = 13
_FRESH: int = 14
STAFF_HABIT: int = 15
# the voices an edge relinks in a measure, named apart from the voices of the answer (node numbers,
# 0 and up): the one it joins, what followed its first node, what led to its other
_JOINED: int = -1
_CUT_AFTER: int = -2
_CUT_BEFORE: int = -3
# rounds of pricing the edges from the voices found; passes of the moves over the piece, and the
# moves kept in a measure in one pass
_ROUNDS: int = 5
_PASSES: int = 2
_MOVES: int = 10
# what an edge a tie, a beam or a tuplet asks for is worth: more than any price
_BOUND: float = 1e6


def _moved(*, end: VoiceEnd, by: Fraction) -> VoiceEnd:
    """A voice end counted from a barline ``by`` quarter notes later."""
    if not by:
        return end
    return replace(
        end,
        silent_from=end.silent_from - by,
        recent=tuple((start - by, pitch) for start, pitch in end.recent),
    )


class GraphSolver:
    """The voices of a graph: the prices of its edges and measures, and the search for the
    cheapest answer. An answer names the voice of each node by a number."""

    def __init__(self, *, graph: VoiceGraph, history: History = HISTORY) -> None:
        self.graph: VoiceGraph = graph
        self.history: History = history
        self.bound: NDArray[np.float64] = np.where(graph.bound, _BOUND, 0.0)
        # the silences no printed rest covers: on each edge, before each node in its measure and
        # after it, should the voice begin or end there
        self.gaps: NDArray[np.float64] = np.array(
            [
                self._edge_gaps(one=one, other=other)
                for one, other in zip(graph.sources, graph.targets, strict=True)
            ]
        )
        self.lead: NDArray[np.float64] = np.array(
            [
                self._uncovered(
                    measure=node.measure,
                    staff=node.strand.staff,
                    start=Fraction(0),
                    end=node.strand.start,
                )
                for node in self.graph.nodes
            ]
        )
        self.trail: NDArray[np.float64] = np.array(
            [
                self._uncovered(
                    measure=node.measure,
                    staff=node.strand.staff,
                    start=node.strand.end,
                    end=self.graph.measures[node.measure].length,
                )
                for node in self.graph.nodes
            ]
        )
        alone: list[VoiceEnd] = [
            end_of(strand=node.strand, before=None) for node in self.graph.nodes
        ]
        self.first: NDArray[np.float64] = np.array(
            [
                self._edge_features(end=alone[one], one=one, other=other)
                for one, other in zip(graph.sources, graph.targets, strict=True)
            ]
        ).reshape(len(graph.sources), len(GRAPH_FEATURES))
        self.first[:, _GAP] = self.gaps
        self._terms: dict[tuple[int, tuple[int, ...]], tuple[int, int, int, int]] = {}

    def solve(self, *, weights: Sequence[float]) -> list[int]:
        """The voice of each node, named by a number: the best assignment by the edges' prices,
        priced again from the voices matched until they stay, then the moves that make the full
        price better."""
        weighed: NDArray[np.float64] = np.asarray(weights, dtype=np.float64)
        voice_of_node: list[int] = self._matched(prices=self.first @ weighed, weighed=weighed)
        for _ in range(_ROUNDS - 1):
            ends: list[VoiceEnd] = self._ends(voice_of_node=voice_of_node)
            features: NDArray[np.float64] = np.array(
                [
                    self._edge_features(end=ends[one], one=one, other=other)
                    for one, other in zip(self.graph.sources, self.graph.targets, strict=True)
                ]
            ).reshape(len(self.graph.sources), len(GRAPH_FEATURES))
            features[:, _GAP] = self.gaps
            features[:, [_UNFILLED, _EXTRA]] = self._measure_changes(voice_of_node=voice_of_node)
            matched: list[int] = self._matched(prices=features @ weighed, weighed=weighed)
            if matched == voice_of_node:
                break
            voice_of_node = matched
        return self._improved(voice_of_node=voice_of_node, weighed=weighed)

    def features_of(self, *, voice_of_node: Sequence[int]) -> NDArray[np.float64]:
        """The features of the whole answer, as the full price counts them."""
        ends: list[VoiceEnd] = self._ends(voice_of_node=voice_of_node)
        before: list[int | None] = self._before(voice_of_node=voice_of_node)
        last: dict[int, int] = {}
        for number, path in enumerate(voice_of_node):
            last[path] = number
        return self._priced(
            voice_of_node=voice_of_node,
            measures=range(len(self.graph.measures)),
            ends=dict(enumerate(ends)),
            before=dict(enumerate(before)),
            is_tail=lambda node: last[voice_of_node[node]] == node,
        )

    # ---- pricing

    def _uncovered(self, *, measure: int, staff: int, start: Fraction, end: Fraction) -> int:
        """1 when a silence from ``start`` to ``end`` in a measure is not covered all its time by
        the printed rests of the staff."""
        if end <= start:
            return 0
        reached: Fraction = start
        for begin, stop in sorted(self.graph.rests.get((measure, staff), [])):
            if stop <= reached:
                continue
            if begin > reached:
                return 1
            reached = stop
            if reached >= end:
                return 0
        return 1

    def _edge_gaps(self, *, one: int, other: int) -> int:
        """The silences on an edge no printed rest covers: between the two in one measure, or at
        the end of the first's measure and the start of the other's."""
        first: Node = self.graph.nodes[one]
        then: Node = self.graph.nodes[other]
        if first.measure == then.measure:
            return self._uncovered(
                measure=first.measure,
                staff=first.strand.staff,
                start=first.strand.end,
                end=then.strand.start,
            )
        return self._uncovered(
            measure=first.measure,
            staff=first.strand.staff,
            start=first.strand.end,
            end=self.graph.measures[first.measure].length,
        ) + self._uncovered(
            measure=then.measure, staff=then.strand.staff, start=Fraction(0), end=then.strand.start
        )

    def _edge_features(self, *, end: VoiceEnd, one: int, other: int) -> list[float]:
        """The features of an edge from a node whose voice holds ``end`` (counted from that node's
        barline) to a later node; the silences are left to the caller."""
        then: Node = self.graph.nodes[other]
        strand: Strand = then.strand
        last: VoiceEnd = _moved(end=end, by=then.offset - self.graph.nodes[one].offset)
        length: Fraction = self.graph.measures[then.measure].length
        history: History = self.history
        first: Chord = strand.chords[0]
        features: list[float] = [0.0] * len(GRAPH_FEATURES)
        features[_SLURS] = float(len(self.graph.slurred[other] - {one}))
        leap: float = abs(first.pitch - last.pitch)
        # how far the voice has grown, from nothing to fully
        grown: float = min(1.0, last.notes / history.settled)
        features[_LEAP] = leap / 12
        # the stem, the length and the span count only where another strand of the staff sounds
        if not strand.alone:
            if strand.up is not None and last.up is not None and strand.up != last.up:
                features[_TURN] = 1.0
            features[_SPAN] = abs((first.high - first.low) - (last.high - last.low)) / 12
            if first.end - first.start != last.length:
                features[_LENGTH] = 1.0
        silent: float = float((strand.start - last.silent_from) / length)
        # a strand read to start before the voice's last chord ends waits nothing
        features[_WAIT] = math.log2(1 + max(0.0, silent)) if history.saturated else silent
        if strand.staff != last.staff:
            features[_STAFF] = 1.0
            # the voice's own habit against the usual share of changes: a cost where it changes
            # staff less often than usual, held to more firmly as it forms
            own: float = (last.changes + history.pull * history.changes) / (
                last.goes + history.pull
            )
            features[STAFF_HABIT] = max(0.0, 1 - own / history.changes) * grown
        recent: list[float] = [
            pitch for start, pitch in last.recent if start >= strand.start - history.window * length
        ]
        if recent:
            features[_REGISTER] = abs(first.pitch - sum(recent) / len(recent)) / 12
        return features

    def _grown(self, *, before: VoiceEnd | None, earlier: int | None, node: int) -> VoiceEnd:
        """What a voice holds once ``node`` goes in, after holding ``before`` at ``earlier``."""
        then: Node = self.graph.nodes[node]
        if before is None or earlier is None:
            return end_of(strand=then.strand, before=None)
        moved: VoiceEnd = _moved(end=before, by=then.offset - self.graph.nodes[earlier].offset)
        return end_of(
            strand=then.strand,
            before=moved,
            returned=then.strand.start - moved.silent_from
            >= self.graph.measures[then.measure].length,
        )

    def _before(self, *, voice_of_node: Sequence[int]) -> list[int | None]:
        """Of each node, the one before it in its voice."""
        latest: dict[int, int] = {}
        before: list[int | None] = []
        for number, path in enumerate(voice_of_node):
            before.append(latest.get(path))
            latest[path] = number
        return before

    def _ends(self, *, voice_of_node: Sequence[int]) -> list[VoiceEnd]:
        """Of each node, what its voice holds once it goes in."""
        ends: list[VoiceEnd] = []
        for number, earlier in enumerate(self._before(voice_of_node=voice_of_node)):
            ends.append(
                self._grown(
                    before=None if earlier is None else ends[earlier], earlier=earlier, node=number
                )
            )
        return ends

    def _measure_terms(
        self, *, measure: int, voice_of_node: Sequence[int]
    ) -> tuple[int, int, int, int]:
        """Of a measure whose nodes are in ``voice_of_node``, once its rests are placed: the unseen
        rests, the staves no voice fills, the voices beyond the fewest it needs and the rests no
        voice takes."""
        order: dict[int, int] = {}
        voice_of: list[int] = [-1] * len(self.graph.measures[measure].strands)
        for node, path in zip(self.graph.in_measure[measure], voice_of_node, strict=True):
            voice: int = order.setdefault(path, len(order))
            for place in self.graph.nodes[node].places:
                voice_of[place] = voice
        key: tuple[int, tuple[int, ...]] = (measure, tuple(voice_of))
        terms: tuple[int, int, int, int] | None = self._terms.get(key)
        if terms is None:
            rest_voice, homeless = place_rests(
                measure=self.graph.measures[measure], voice_of=voice_of
            )
            unseen, unfilled = unseen_rests(
                measure=self.graph.measures[measure], voice_of=voice_of, rest_voice=rest_voice
            )
            terms = (unseen, unfilled, max(0, len(order) - self.graph.need[measure]), homeless)
            self._terms[key] = terms
        return terms

    def _measure_changes(self, *, voice_of_node: Sequence[int]) -> NDArray[np.float64]:
        """Of each edge, how the staves no voice fills and the voices beyond the fewest change
        where it is taken into ``voice_of_node``: the first node's voice goes on into the other's
        and what followed, what followed the first and what led to the other become voices of
        their own."""
        position: list[int] = []
        seen: dict[int, int] = {}
        for voice in voice_of_node:
            position.append(seen.get(voice, 0))
            seen[voice] = position[-1] + 1
        held: dict[int, tuple[int, int, int, int]] = {
            measure: self._measure_terms(
                measure=measure, voice_of_node=[voice_of_node[node] for node in nodes]
            )
            for measure, nodes in enumerate(self.graph.in_measure)
        }
        changes: NDArray[np.float64] = np.zeros((len(self.graph.sources), 2))
        for edge, (one, other) in enumerate(
            zip(self.graph.sources, self.graph.targets, strict=True)
        ):
            first, then = voice_of_node[one], voice_of_node[other]
            if first == then and position[other] == position[one] + 1:
                continue

            for measure in {self.graph.nodes[one].measure, self.graph.nodes[other].measure}:
                relinked: list[int] = []
                for node in self.graph.in_measure[measure]:
                    path: int = voice_of_node[node]
                    goes_on: bool = position[node] >= position[other]
                    if path == first and (
                        position[node] <= position[one] or (then == first and goes_on)
                    ):
                        relinked.append(_JOINED)
                    elif path == first:
                        relinked.append(_CUT_AFTER)
                    elif path == then:
                        relinked.append(_JOINED if goes_on else _CUT_BEFORE)
                    else:
                        relinked.append(path)
                now: tuple[int, int, int, int] = self._measure_terms(
                    measure=measure, voice_of_node=relinked
                )
                changes[edge, 0] += now[1] - held[measure][1]
                changes[edge, 1] += now[2] - held[measure][2]
        return changes

    def _matched(self, *, prices: NDArray[np.float64], weighed: NDArray[np.float64]) -> list[int]:
        """The best assignment of the edges against beginning and ending voices: each node with at
        most one edge in and one out. The voices are named by their first node."""
        begin: NDArray[np.float64] = weighed[_BEGIN] + weighed[_GAP] * self.lead
        finish: NDArray[np.float64] = weighed[_GAP] * self.trail
        gains: NDArray[np.float64] = (
            prices - begin[self.graph.targets] - finish[self.graph.sources] + self.bound
        )
        kept: NDArray[np.bool_] = gains > 0
        sources: NDArray[np.int64] = self.graph.sources[kept]
        targets: NDArray[np.int64] = self.graph.targets[kept]
        rows, row_of = np.unique(sources, return_inverse=True)
        columns, column_of = np.unique(targets, return_inverse=True)
        costs: NDArray[np.float64] = np.zeros((len(rows), len(columns)))
        costs[row_of, column_of] = -gains[kept]
        chosen_rows, chosen_columns = linear_sum_assignment(costs)
        following: dict[int, int] = {
            int(rows[row]): int(columns[column])
            for row, column in zip(chosen_rows, chosen_columns, strict=True)
            if costs[row, column] < 0
        }
        voice_of_node: list[int] = list(range(len(self.graph.nodes)))
        for number in range(len(self.graph.nodes)):
            if number in following:
                voice_of_node[following[number]] = voice_of_node[number]
        return voice_of_node

    def _priced(
        self,
        *,
        voice_of_node: Sequence[int],
        measures: range,
        ends: Mapping[int, VoiceEnd],
        before: Mapping[int, int | None],
        is_tail: Callable[[int], bool],
    ) -> NDArray[np.float64]:
        """The full-price features of some measures: the edges into their nodes, the voices begun
        there and the terms of each measure; ``ends`` and ``before`` hold what their voices held
        and the node before each, ``is_tail`` tells a node no voice goes on from."""
        total: NDArray[np.float64] = np.zeros(len(GRAPH_FEATURES))
        for measure in measures:
            length: Fraction = self.graph.measures[measure].length
            for node in self.graph.in_measure[measure]:
                earlier: int | None = before[node]
                if earlier is not None:
                    total += self._edge_features(end=ends[earlier], one=earlier, other=node)
                    continue
                total[_BEGIN] += 1
                # the latest end left within the recent measures: 1 at the barline, less earlier
                barline: Fraction = self.graph.nodes[node].offset
                left: list[Fraction] = []
                for index in range(max(0, measure - self.history.recent), measure):
                    for other in self.graph.in_measure[index]:
                        silent_for: Fraction = barline - self.graph.nodes[other].end
                        if is_tail(other) and silent_for <= self.history.recent * length:
                            left.append(silent_for)
                if left:
                    total[_FRESH] += 1 / (1 + float(min(left) / length))
            unseen, unfilled, extra, homeless = self._measure_terms(
                measure=measure,
                voice_of_node=[voice_of_node[node] for node in self.graph.in_measure[measure]],
            )
            total[_GAP] += unseen
            total[_UNFILLED] += unfilled
            total[_EXTRA] += extra
            total[_HOMELESS] += homeless
            total[_CROSS] += self._crossings(
                measure=measure, voice_of_node=voice_of_node, ends=ends, before=before
            )
        return total

    def _crossings(
        self,
        *,
        measure: int,
        voice_of_node: Sequence[int],
        ends: Mapping[int, VoiceEnd],
        before: Mapping[int, int | None],
    ) -> int:
        """The times two voices sounding at once cross in a measure: as a node goes on from the
        voice's last chord, another voice sounding then was on the other side of it before."""
        crossed: int = 0
        for node in self.graph.in_measure[measure]:
            earlier: int | None = before[node]
            if earlier is None:
                continue
            start: Fraction = self.graph.nodes[node].strand.start
            pitch: float = self.graph.nodes[node].strand.chords[0].pitch
            last: float = ends[earlier].pitch
            for other in self.graph.in_measure[measure]:
                strand: Strand = self.graph.nodes[other].strand
                if (
                    voice_of_node[other] == voice_of_node[node]
                    or not strand.start <= start < strand.end
                ):
                    continue
                sounding: list[float] = [
                    chord.pitch for chord in strand.chords if chord.start <= start
                ]
                held: int | None = before[other]
                then: float | None = (
                    sounding[-2]
                    if len(sounding) > 1
                    else None
                    if held is None
                    else ends[held].pitch
                )
                if then is not None and last != then and pitch != sounding[-1]:
                    crossed += (last > then) != (pitch > sounding[-1])
        return crossed

    # ---- moves

    def _improved(self, *, voice_of_node: list[int], weighed: NDArray[np.float64]) -> list[int]:
        """The answer after the moves that make the full price of a measure and the next one
        better: two voices exchange what they hold from a time on, or a node goes to another voice
        or to a new one. A move keeps every voice in order in time and what a tie, a beam or a
        tuplet binds."""
        voice_of_node = list(voice_of_node)
        new: int = len(self.graph.nodes)
        bound: list[tuple[int, int]] = [
            (int(self.graph.sources[edge]), int(self.graph.targets[edge]))
            for edge in np.flatnonzero(self.bound)
        ]
        for _ in range(_PASSES):
            changed: bool = False
            ends: list[VoiceEnd] = self._ends(voice_of_node=voice_of_node)
            latest: dict[int, int] = {}
            for measure in range(len(self.graph.measures)):
                window: range = range(measure, min(measure + 2, len(self.graph.measures)))
                later: set[int] = {
                    voice_of_node[node]
                    for index in range(window.stop, len(self.graph.measures))
                    for node in self.graph.in_measure[index]
                }
                own: list[int] = self.graph.in_measure[measure]
                for _ in range(_MOVES):
                    held: float = float(
                        weighed
                        @ self._window_price(
                            voice_of_node=voice_of_node,
                            window=window,
                            ends=ends,
                            latest=latest,
                            later=later,
                        )
                    )
                    best: tuple[float, list[int] | None] = (1e-9, None)
                    for tried in self._moves(voice_of_node=voice_of_node, own=own, new=new):
                        if not self._keeps(
                            voice_of_node=tried,
                            window=window,
                            latest=latest,
                            bound=bound,
                            held=voice_of_node,
                        ):
                            continue
                        gain: float = (
                            float(
                                weighed
                                @ self._window_price(
                                    voice_of_node=tried,
                                    window=window,
                                    ends=ends,
                                    latest=latest,
                                    later=later,
                                )
                            )
                            - held
                        )
                        if gain > best[0]:
                            best = (gain, tried)
                    if best[1] is None:
                        break
                    voice_of_node = best[1]
                    new += 1
                    changed = True
                    ends = self._ends(voice_of_node=voice_of_node)
                for node in own:
                    latest[voice_of_node[node]] = node
            if not changed:
                break
        return voice_of_node

    def _moves(
        self, *, voice_of_node: Sequence[int], own: Sequence[int], new: int
    ) -> list[list[int]]:
        """The moves tried in a measure whose nodes are ``own``; ``new`` names a voice of its
        own."""
        tried: list[list[int]] = []
        voices: list[int] = sorted({voice_of_node[node] for node in own})
        starts: list[Fraction] = sorted({self.graph.nodes[node].strand.start for node in own})
        for index, one in enumerate(voices):
            for other in voices[index + 1 :]:
                for start in starts:
                    moved: list[int] = list(voice_of_node)
                    for node in own:
                        if self.graph.nodes[node].strand.start >= start:
                            if voice_of_node[node] == one:
                                moved[node] = other
                            elif voice_of_node[node] == other:
                                moved[node] = one
                    if moved != voice_of_node:
                        tried.append(moved)
        for node in own:
            for voice in [*voices, new]:
                if voice != voice_of_node[node]:
                    moved = list(voice_of_node)
                    moved[node] = voice
                    tried.append(moved)
        return tried

    def _keeps(
        self,
        *,
        voice_of_node: Sequence[int],
        window: range,
        latest: Mapping[int, int],
        bound: Sequence[tuple[int, int]],
        held: Sequence[int],
    ) -> bool:
        """Whether every voice of the window stays in order in time, from what it held before it,
        and every pair bound together before stays together."""
        last: dict[int, int] = dict(latest)
        for measure in window:
            for node in self.graph.in_measure[measure]:
                earlier: int | None = last.get(voice_of_node[node])
                if (
                    earlier is not None
                    and self.graph.nodes[earlier].end > self.graph.nodes[node].start
                ):
                    return False
                last[voice_of_node[node]] = node
        return all(
            voice_of_node[one] == voice_of_node[other]
            for one, other in bound
            if held[one] == held[other]
        )

    def _window_price(
        self,
        *,
        voice_of_node: Sequence[int],
        window: range,
        ends: Sequence[VoiceEnd],
        latest: Mapping[int, int],
        later: set[int],
    ) -> NDArray[np.float64]:
        """The full-price features of the window's measures for ``voice_of_node``, which differ from
        the answer ``ends`` was found for in the window's first measure only; ``latest`` holds the
        last node of each voice before the window, ``later`` the voices that sound after it."""
        before: dict[int, int | None] = {}
        own: dict[int, VoiceEnd] = {}
        last: dict[int, int] = dict(latest)
        for measure in window:
            for node in self.graph.in_measure[measure]:
                earlier: int | None = last.get(voice_of_node[node])
                before[node] = earlier
                held: VoiceEnd | None = None if earlier is None else own.get(earlier, ends[earlier])
                own[node] = self._grown(before=held, earlier=earlier, node=node)
                last[voice_of_node[node]] = node
        for earlier in before.values():
            if earlier is not None:
                own.setdefault(earlier, ends[earlier])

        def is_tail(node: int) -> bool:
            return last.get(voice_of_node[node]) == node and voice_of_node[node] not in later

        return self._priced(
            voice_of_node=voice_of_node, measures=window, ends=own, before=before, is_tail=is_tail
        )
