"""How found voices are graded against the voices of a score file: notes in the wrong voice by
measure and over the whole piece, the lines broken over the barline and the links of the file's
voices kept.

How much a voice line broken over the barline weighs: each time a file voice sounds again it should
be in the line that held it the last time. When it is not, the error weighs how near the two times
are and how alike the voice is then and now: a voice that goes on at the next barline weighs most,
one back after a long silence less, and one that comes back quite unlike itself hardly at all, as a
reader would not take it for the same."""

from collections import Counter
from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise


@dataclass(frozen=True, slots=True)
class Continuity:
    """The settings of the weight: ``nearness`` / measures of silence, at most 1, times the
    likeness of the register (1 within ``alike`` semitones of the voice's mean pitch the last
    time, 0 from ``unlike`` on, straight between) times ``other_staff`` when it changed staff."""

    nearness: float = 1.0
    alike: float = 5.0
    unlike: float = 12.0
    other_staff: float = 0.5

    def weight(self, *, silence: int, before: float, after: float, same_staff: bool) -> float:
        """The weight of the voice going on after ``silence`` measures (1 for the next one),
        from a mean pitch of ``before`` to one of ``after``."""
        distance: float = abs(after - before)
        likeness: float = (
            1.0
            if distance <= self.alike
            else 0.0
            if distance >= self.unlike
            else (self.unlike - distance) / (self.unlike - self.alike)
        )
        return (
            min(1.0, self.nearness / silence) * likeness * (1.0 if same_staff else self.other_staff)
        )


@dataclass(frozen=True, slots=True)
class GradedNote:
    """A note to grade: its piece, measure, staff and stem, the file's voice, the voice it was read
    in (any label that tells the measure's voices apart) and the line of the piece that voice is
    part of (one that tells the piece's lines apart)."""

    piece: Hashable
    measure: Hashable
    staff: int
    up: bool | None
    truth: Hashable
    read: Hashable
    line: Hashable
    pitch: float = 0.0
    # where the measure stands in the piece, to tell the measures before it
    order: tuple[int, int] = (0, 0)
    # the strand the note is in, by its place in the measure (-1 where strands are not known),
    # and when the strand starts
    strand: int = -1
    start: Fraction = Fraction(0)


def _matched(*, shared: Counter[tuple[Hashable, Hashable]]) -> dict[Hashable, Hashable]:
    """Voices read matched to the file's greedily, the pair sharing most notes first; an even
    count is settled by the labels, not by the order."""
    matched: dict[Hashable, Hashable] = {}
    for read, truth in sorted(shared, key=lambda pair: (-shared[pair], str(pair))):
        if read not in matched and truth not in matched.values():
            matched[read] = truth
    return matched


def wrong_notes(
    *, notes: Sequence[GradedNote], whole_piece: bool = False
) -> dict[str, tuple[int, int]]:
    """Of each case, the notes read in the wrong voice and all its notes. By measure (the
    measures with two or more file voices): the voices read in a measure are matched to its file
    voices. Over the whole piece: the lines read are matched to the file's voices of the piece,
    every measure counts, and a note is wrong when its line maps to another file voice."""
    of_measure: dict[Hashable, list[GradedNote]] = {}
    of_piece: dict[Hashable, Counter[tuple[Hashable, Hashable]]] = {}
    for note in notes:
        of_measure.setdefault(note.measure, []).append(note)
        of_piece.setdefault(note.piece, Counter())[(note.line, note.truth)] += 1
    lines_matched: dict[Hashable, dict[Hashable, Hashable]] = {
        piece: _matched(shared=shared) for piece, shared in of_piece.items()
    }
    counted: dict[str, list[int]] = {case: [0, 0] for case in _CASES}
    for own in of_measure.values():
        voices: set[Hashable] = {note.truth for note in own}
        if len(voices) < 2 and not whole_piece:
            continue
        matched: dict[Hashable, Hashable] = (
            lines_matched[own[0].piece]
            if whole_piece
            else _matched(shared=Counter((note.read, note.truth) for note in own))
        )
        staves_of: dict[Hashable, list[int]] = {}
        stems_of: dict[Hashable, list[bool | None]] = {}
        for note in own:
            staves_of.setdefault(note.truth, []).append(note.staff)
            stems_of.setdefault(note.truth, []).append(note.up)
        home: dict[Hashable, int] = {
            voice: max((0, 1), key=staves.count) for voice, staves in staves_of.items()
        }
        usual: dict[Hashable, bool | None] = {
            voice: max(sorted(set(stems), key=str), key=stems.count)
            for voice, stems in stems_of.items()
        }
        crossing: bool = any(len(set(staves)) > 1 for staves in staves_of.values())
        on_staff: list[int] = [
            len({note.truth for note in own if note.staff == staff}) for staff in (0, 1)
        ]
        for note in own:
            cases: list[str] = ["all notes"]
            if len(voices) == 2:
                cases.append("measures of 2 voices")
            cases.append(
                ("staves of 1 voice", "staves of 2 voices", "staves of 3 or more voices")[
                    min(on_staff[note.staff], 3) - 1
                ]
            )
            if note.up != usual[note.truth]:
                cases.append("notes whose stem is not their voice's usual one")
            if note.staff != home[note.truth]:
                cases.append("notes off their voice's home staff")
            if crossing:
                cases.append("measures where a voice is on both staves")
            wrong: bool = matched.get(note.line if whole_piece else note.read) != note.truth
            for case in cases:
                counted[case][0] += wrong
                counted[case][1] += 1
    return {case: (wrong, total) for case, (wrong, total) in counted.items()}


def broken_lines(
    *, notes: Sequence[GradedNote], continuity: Continuity
) -> tuple[float, float, list[tuple[float, Hashable, Hashable, Hashable]]]:
    """Of each time a file voice sounds again, whether it is in the line that held it the last
    time it sounded, weighed by ``continuity``: the weight of the broken ones, that of all, and the
    broken ones as (weight, piece, measure, file voice), the heaviest first. A voice's line in a
    measure is the one most of its notes are in."""
    of_measure: dict[Hashable, list[GradedNote]] = {}
    for note in notes:
        of_measure.setdefault(note.measure, []).append(note)
    of_piece: dict[Hashable, list[list[GradedNote]]] = {}
    for own in sorted(of_measure.values(), key=lambda own: own[0].order):
        of_piece.setdefault(own[0].piece, []).append(own)
    broken: float = 0.0
    total: float = 0.0
    found: list[tuple[float, Hashable, Hashable, Hashable]] = []
    for measures in of_piece.values():
        # of each file voice, where it sounded last: measure, line, mean pitch, staff
        last: dict[Hashable, tuple[int, Hashable, float, int]] = {}
        for index, own in enumerate(measures):
            of_voice: dict[Hashable, list[GradedNote]] = {}
            for note in own:
                of_voice.setdefault(note.truth, []).append(note)
            for voice, held in of_voice.items():
                lines: list[Hashable] = [note.line for note in held]
                line: Hashable = max(sorted(set(lines), key=str), key=lines.count)
                pitch: float = sum(note.pitch for note in held) / len(held)
                staves: list[int] = [note.staff for note in held]
                staff: int = max((0, 1), key=staves.count)
                if voice in last:
                    then, then_line, then_pitch, then_staff = last[voice]
                    weight: float = continuity.weight(
                        silence=index - then,
                        before=then_pitch,
                        after=pitch,
                        same_staff=staff == then_staff,
                    )
                    total += weight
                    if line != then_line:
                        broken += weight
                        found.append((weight, own[0].piece, own[0].measure, voice))
                last[voice] = (index, line, pitch, staff)
    return broken, total, sorted(found, key=lambda error: -error[0])


def kept_links(
    *, notes: Sequence[GradedNote], continuity: Continuity
) -> tuple[dict[str, tuple[int, int]], tuple[float, float]]:
    """The links of the file's voices, a strand of a voice to its next strand: of each case, how
    many the model keeps in one line, and of how many; and the same over all links with a link
    over silence weighed less, ``continuity.nearness`` over the measures it spans. A swap of two
    lines breaks a link of each, not every note after it. Notes of unknown strands are left out."""
    strands: dict[Hashable, list[GradedNote]] = {}
    of_measure: dict[Hashable, list[GradedNote]] = {}
    for note in notes:
        if note.strand >= 0:
            strands.setdefault((note.measure, note.strand), []).append(note)
            of_measure.setdefault(note.measure, []).append(note)
    # of each measure: how many file voices it holds, and whether one stands on both staves
    tags: dict[Hashable, tuple[int, bool]] = {}
    for measure, own in of_measure.items():
        staves: dict[Hashable, set[int]] = {}
        for note in own:
            staves.setdefault(note.truth, set()).add(note.staff)
        tags[measure] = (len(staves), any(len(held) > 1 for held in staves.values()))
    # of each file voice of each piece, its strands in order: (order, start, line, staff, measure)
    chains: dict[
        tuple[Hashable, Hashable], list[tuple[tuple[int, int], Fraction, Hashable, int, Hashable]]
    ] = {}
    for held in strands.values():
        truths: list[Hashable] = [note.truth for note in held]
        truth: Hashable = max(sorted(set(truths), key=str), key=truths.count)
        lines: list[Hashable] = [note.line for note in held]
        staves_held: list[int] = [note.staff for note in held]
        first: GradedNote = held[0]
        chains.setdefault((first.piece, truth), []).append(
            (
                first.order,
                first.start,
                max(sorted(set(lines), key=str), key=lines.count),
                max((0, 1), key=staves_held.count),
                first.measure,
            )
        )
    counted: dict[str, list[int]] = {case: [0, 0] for case in _LINK_CASES}
    kept_weight: float = 0.0
    all_weight: float = 0.0
    for chain in chains.values():
        chain.sort(key=lambda link: (link[0], link[1]))
        for then, after in pairwise(chain):
            kept: bool = then[2] == after[2]
            apart: int = after[0][1] - then[0][1]
            voices, crossing = tags[after[4]]
            cases: list[str] = [
                "all links",
                "inside a measure" if apart == 0 else "over the barline",
            ]
            if apart >= 2:
                cases.append("after a measure or more of silence")
            if then[3] != after[3]:
                cases.append("the voice goes over to the other staff")
            if voices >= 2:
                cases.append(
                    f"measures of {min(voices, 4)}{' or more' if voices >= 4 else ''} voices"
                )
            if crossing:
                cases.append("measures where a voice is on both staves")
            for case in cases:
                counted[case][0] += kept
                counted[case][1] += 1
            weight: float = 1.0 if apart == 0 else min(1.0, continuity.nearness / apart)
            all_weight += weight
            kept_weight += weight * kept
    return {case: (kept, total) for case, (kept, total) in counted.items()}, (
        kept_weight,
        all_weight,
    )


# the cases the wrong notes are counted by, the hard ones last
_CASES: tuple[str, ...] = (
    "all notes",
    "measures of 2 voices",
    "staves of 1 voice",
    "staves of 2 voices",
    "staves of 3 or more voices",
    "notes whose stem is not their voice's usual one",
    "notes off their voice's home staff",
    "measures where a voice is on both staves",
)


# the cases the links are counted by
_LINK_CASES: tuple[str, ...] = (
    "all links",
    "inside a measure",
    "over the barline",
    "after a measure or more of silence",
    "the voice goes over to the other staff",
    "measures of 2 voices",
    "measures of 3 voices",
    "measures of 4 or more voices",
    "measures where a voice is on both staves",
)
