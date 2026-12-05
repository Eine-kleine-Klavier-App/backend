"""From the reading of a piece (``read_piece``) to the score as the app's import takes it: the
voices of the piece, then the assembly. What cannot be written is left out and reported, as is every
doubt; the music is not bent to make it fit."""

from collections.abc import Mapping, Sequence
from dataclasses import replace
from fractions import Fraction

from omr.read.kinds import Kind
from omr.read.piece import PieceReading, read_piece
from omr.read.rules.attributes import Attributes, Clef
from omr.read.rules.links import Links
from omr.read.rules.notes import MeasureNotes, Note
from omr.read.rules.timing import (
    DEFAULT_TIME,
    MeasureTimes,
    Ratio,
    sounding,
)
from omr.read.symbols import PageSymbols
from omr.read.voices.measure_voices import MeasureVoices
from omr.read.voices.piece_voices import assign_piece_voices
from piano_app.application.contracts.importing import (
    ImportIssue,
    ImportRefusedError,
    IssueKind,
    SourceClef,
    SourceKey,
    SourceMeasure,
    SourceNote,
    SourceOctaveShift,
    SourcePitch,
    SourceScore,
    SourceSlur,
    SourceTime,
)

_CLEF_SIGNS: dict[Kind, str] = {Kind.CLEF_G: "G", Kind.CLEF_F: "F", Kind.CLEF_C: "C"}
# MusicXML tells apart the slurs open at once by the numbers 1 to 6
_SLUR_NUMBERS: int = 6
# the size MusicXML writes of an octave line that moves its notes by one or two octaves
_OCTAVE_SIZES: dict[int, int] = {1: 8, 2: 15}
# the name of a written value, by its length in quarter notes without dots
_TYPE_NAMES: dict[Fraction, str] = {
    Fraction(4): "whole",
    Fraction(2): "half",
    Fraction(1): "quarter",
    Fraction(1, 2): "eighth",
    Fraction(1, 4): "16th",
    Fraction(1, 8): "32nd",
    Fraction(1, 16): "64th",
}


def _source_note(
    *,
    onset: Fraction,
    value: Fraction,
    voice: int,
    staff: int,
    pitch: SourcePitch | None,
    dots: int,
    is_measure_rest: bool = False,
    is_chord_member: bool = False,
    beam: str | None = None,
    stem: str | None = None,
    ratio: Ratio | None = None,
) -> SourceNote:
    """``value`` is the written length."""
    return SourceNote(
        onset=onset,
        duration=sounding(value=value, ratio=ratio),
        voice=voice,
        staff=staff,
        pitch=pitch,
        written_type=None
        if is_measure_rest
        else _TYPE_NAMES.get(value / (2 - Fraction(1, 2**dots)), "128th"),
        dots=0 if is_measure_rest else dots,
        tuplet=ratio,
        is_chord_member=is_chord_member,
        is_grace=False,
        is_slashed=False,
        is_measure_rest=is_measure_rest,
        tie_start=False,
        tie_stop=False,
        articulations=frozenset(),
        ornament=None,
        fingering=None,
        beam=beam,
        stem=stem,
    )


def _on_grid(*, time: Fraction) -> bool:
    """Whether a time lies on the grid of 32nds, from which any gap can be written as rests."""
    return (time * 8).denominator == 1


def spellable(*, elements: Sequence[tuple[Fraction, Fraction, Ratio | None]]) -> bool:
    """Whether the app can write a voice of a measure. ``elements`` are the (start, end, ratio of
    a tuplet) of its notes and rests: a plain one starts and ends on the grid; those of a tuplet
    follow one another from the grid to the grid until they are as long as the tuplet's number of
    its shortest. A group right after one of another length cannot be written: the app takes the
    two for one tuplet."""
    # the (start, end, written length) of the tuplet being gathered, and its ratio
    group: list[tuple[Fraction, Fraction, Fraction]] = []
    ratio: Ratio | None = None
    # where the last whole group ends and how long its shortest note is written
    before: tuple[Fraction, Fraction] | None = None
    for start, end, own in sorted(set(elements), key=lambda item: item[:2]):
        if own is None:
            if group or not (_on_grid(time=start) and _on_grid(time=end)):
                return False
            continue
        if group and (own != ratio or start != group[-1][1]):
            return False
        ratio = own
        group.append((start, end, (end - start) * own[0] / own[1]))
        total: Fraction = sum((written for _, _, written in group), start=Fraction(0))
        shortest: Fraction = min(written for _, _, written in group)
        if total == own[0] * shortest:
            if not (_on_grid(time=group[0][0]) and _on_grid(time=end)):
                return False
            if before is not None and before[0] == group[0][0] and before[1] != shortest:
                return False
            before = (end, shortest)
            group = []
        elif total > own[0] * shortest:
            return False
    return not group


def _beam_places(
    *, links: Links, read: MeasureNotes, times: MeasureTimes, voices: MeasureVoices
) -> dict[int, str]:
    """Where each beamed note stands in its beam, by the note's number."""
    places: dict[int, str] = {}
    for beam in links.beams:
        # the notes of each chord under the beam, by the voice and the start
        chords: dict[tuple[int, Fraction], list[int]] = {}
        for number, note in enumerate(read.notes):
            if note.stem in beam.stems:
                chords.setdefault((voices.notes[number], times.notes[number]), []).append(number)
        for voice in {voice for voice, _ in chords}:
            run: list[tuple[int, Fraction]] = sorted(key for key in chords if key[0] == voice)
            if len(run) < 2:
                continue
            for position, key in enumerate(run):
                for number in chords[key]:
                    places[number] = (
                        "begin" if position == 0 else "end" if key == run[-1] else "continue"
                    )
    return places


def _notes_of(
    *,
    links: Links,
    read: MeasureNotes,
    times: MeasureTimes,
    voices: MeasureVoices,
    length: Fraction,
    label: str,
    issues: list[ImportIssue],
) -> tuple[list[SourceNote], dict[int, int]]:
    """The measure's notes and rests, and which of them each read note became, by its number."""
    beams: dict[int, str] = _beam_places(links=links, read=read, times=times, voices=voices)
    notes: list[SourceNote] = []
    made: dict[int, int] = {}
    left_out: dict[str, Fraction] = {}
    # the spelling written for each (voice, start, sounding pitch): a head of two stems, or one
    # found twice, is written once in a voice, and a chord cannot sound one pitch twice
    written: dict[tuple[int, Fraction, int], tuple[str, int]] = {}
    # the (start, end, ratio) of what fits into the measure, by voice
    spans: dict[int, list[tuple[Fraction, Fraction, Ratio | None]]] = {}
    for number, held in enumerate(read.notes):
        ratio: Ratio | None = times.tuplets.get(number)
        end: Fraction = times.notes[number] + sounding(value=held.value, ratio=ratio)
        if voices.notes[number] and number not in times.past:
            spans.setdefault(voices.notes[number], []).append((times.notes[number], end, ratio))
    for number, rest in enumerate(read.rests):
        ratio = times.rest_tuplets.get(number)
        end = times.rests[number] + sounding(value=rest.value, ratio=ratio)
        if voices.rests[number] and number not in times.filling | times.rests_past:
            spans.setdefault(voices.rests[number], []).append((times.rests[number], end, ratio))
    # a voice the app cannot write is left out of the measure as a whole: a gap it leaves could
    # not be filled with rests, and the whole file would be refused
    unwritable: set[int] = {
        voice for voice, elements in spans.items() if not spellable(elements=elements)
    }
    starts: set[tuple[int, Fraction]] = set()
    order: list[int] = sorted(
        range(len(read.notes)),
        key=lambda item: (voices.notes[item], times.notes[item], read.notes[item].y),
    )
    for number in order:
        note: Note = read.notes[number]
        voice: int = voices.notes[number]
        onset: Fraction = times.notes[number]
        ratio = times.tuplets.get(number)
        if number in times.past:
            left_out.setdefault("A note does not fit into its measure and is left out.", onset)
            continue
        if voice == 0:
            left_out.setdefault("A staff has more lines at once than there are voices.", onset)
            continue
        if voice in unwritable:
            left_out.setdefault("A voice with a rhythm the score cannot write is left out.", onset)
            continue
        key: tuple[int, Fraction, int] = (voice, onset, note.midi)
        if key in written:
            if written[key] != (note.step, note.alter):
                left_out.setdefault("Two notes of a chord sound the same; one is left out.", onset)
            continue
        written[key] = (note.step, note.alter)
        made[number] = len(notes)
        notes.append(
            _source_note(
                onset=onset,
                value=note.value,
                ratio=ratio,
                voice=voice,
                staff=note.staff + 1,
                pitch=SourcePitch(step=note.step, alter=note.alter, octave=note.octave),
                dots=note.dots,
                is_chord_member=(voice, onset) in starts,
                beam=beams.get(number),
                stem=None if note.stem is None else "up" if links.stems[note.stem].up else "down",
            )
        )
        starts.add((voice, onset))

    for number, rest in enumerate(read.rests):
        fills: bool = number in times.filling
        value: Fraction = length if fills else rest.value
        ratio = times.rest_tuplets.get(number)
        if voices.rests[number] in unwritable:
            continue
        if number in times.rests_past or not voices.rests[number]:
            left_out.setdefault("A rest does not fit into its measure.", times.rests[number])
        else:
            notes.append(
                _source_note(
                    onset=times.rests[number],
                    value=value,
                    voice=voices.rests[number],
                    staff=rest.staff + 1,
                    pitch=None,
                    dots=rest.dots,
                    is_measure_rest=fills,
                    ratio=ratio,
                )
            )
    issues.extend(
        ImportIssue(kind=IssueKind.SKIPPED, measure=label, message=message, onset=onset)
        for message, onset in left_out.items()
    )
    return notes, made


def _clefs_of(
    *,
    given: Attributes,
    read: MeasureNotes,
    times: MeasureTimes,
    held: list[Clef | None],
    length: Fraction,
) -> list[SourceClef]:
    """The clefs the measure has to state; ``held`` is the clef of each staff and is moved on."""
    clefs: list[tuple[int, Fraction, Clef]] = [
        (staff, Fraction(0), clef) for staff, clef in enumerate(given.clefs) if clef != held[staff]
    ]
    for staff, clef in enumerate(given.clefs):
        held[staff] = clef
    for change in given.clef_changes:
        after: list[Fraction] = [
            start
            for start, x, staff in (
                *((s, n.x, n.staff) for s, n in zip(times.notes, read.notes, strict=True)),
                *((s, r.x, r.staff) for s, r in zip(times.rests, read.rests, strict=True)),
            )
            if staff == change.staff and x > change.x and start < length
        ]
        # a clef with nothing after it is stated by the next measure
        if after:
            clefs.append((change.staff, min(after), change.clef))
            held[change.staff] = change.clef
    return [
        SourceClef(
            staff=staff + 1,
            onset=onset,
            sign=_CLEF_SIGNS[clef.kind],
            line=clef.line,
            octave_change=0,
        )
        for staff, onset, clef in clefs
    ]


def _joined(
    *,
    curves: Sequence[tuple[tuple[int, int], tuple[int, int]]],
    notes: list[list[SourceNote]],
    lengths: Sequence[Fraction],
    labels: Sequence[str],
    issues: list[ImportIssue],
) -> list[list[SourceSlur]]:
    """Marks ``notes`` with their ties and gives the slurs of each measure. ``curves`` are the
    notes at the ends of each, as (measure, number in it). A curve between two notes of one pitch
    that follow one another in a voice is a tie, any other a slur."""
    slurs: list[list[SourceSlur]] = [[] for _ in notes]
    numbered: int = 0
    for (measure, number), (other, place) in curves:
        first: SourceNote = notes[measure][number]
        second: SourceNote = notes[other][place]
        if first.voice != second.voice:
            issues.append(
                ImportIssue(
                    kind=IssueKind.SKIPPED,
                    measure=labels[measure],
                    message="A tie or slur between two voices is left out.",
                    onset=first.onset,
                )
            )
            continue
        follows: bool = (other == measure and second.onset == first.onset + first.duration) or (
            other == measure + 1
            and second.onset == 0
            and first.onset + first.duration == lengths[measure]
        )
        if follows and first.pitch == second.pitch:
            notes[measure][number] = replace(first, tie_start=True)
            notes[other][place] = replace(notes[other][place], tie_stop=True)
        elif (measure, first.onset) < (other, second.onset):
            # the numbers tell apart slurs that are open at once
            numbered = numbered % _SLUR_NUMBERS + 1
            for at, note, kind in ((measure, first, "start"), (other, second, "stop")):
                slurs[at].append(
                    SourceSlur(
                        onset=note.onset,
                        kind=kind,
                        number=numbered,
                        voice=note.voice,
                        staff=note.staff,
                    )
                )
    return slurs


def _octave_shifts(
    *, shifted: Mapping[int, Sequence[tuple[int, Fraction, Fraction, int]]], measures: int
) -> list[list[SourceOctaveShift]]:
    """The octave lines of each measure. ``shifted`` holds, for each staff, its notes in order as
    (measure, start, end, octaves): a line runs over the notes that are moved by as much."""
    lines: list[list[SourceOctaveShift]] = [[] for _ in range(measures)]
    for staff, notes in shifted.items():
        open_by: int = 0
        last: tuple[int, Fraction] = (0, Fraction(0))
        # a note moved by nothing after the last closes what is open
        for measure, start, end, octaves in (*notes, (measures, Fraction(0), Fraction(0), 0)):
            if octaves != open_by:
                if open_by:
                    lines[last[0]].append(
                        SourceOctaveShift(
                            onset=last[1],
                            staff=staff,
                            kind="stop",
                            size=_OCTAVE_SIZES[abs(open_by)],
                        )
                    )
                if octaves:
                    lines[measure].append(
                        SourceOctaveShift(
                            onset=start,
                            staff=staff,
                            # MusicXML: "down" is written lower than it sounds
                            kind="down" if octaves > 0 else "up",
                            size=_OCTAVE_SIZES[abs(octaves)],
                        )
                    )
                open_by = octaves
            if octaves:
                last = (measure, max(end, last[1]) if measure == last[0] else end)
    return lines


def _time_issues(*, reading: PieceReading) -> list[ImportIssue]:
    """The time signatures that could not be used, and 4/4 when none was read."""
    issues: list[ImportIssue] = []
    refused: tuple[int, int] | None = None
    for place, time in reading.refused_times:
        if time != refused:
            refused = time
            issues.append(
                ImportIssue(
                    kind=IssueKind.CHANGED,
                    measure=str(place + 1),
                    message=f"The time signature read as {time[0]}/{time[1]} cannot be used.",
                )
            )
    if all(given.time is None for page in reading.pages for given in page.attributes):
        issues.append(
            ImportIssue(
                kind=IssueKind.CHANGED,
                measure=None,
                message="No time signature was read; 4/4 is assumed.",
            )
        )
    return issues


def _reach_of(*, read: MeasureNotes, times: MeasureTimes) -> dict[int, Fraction]:
    """How far each staff that holds something reaches in the measure."""
    reach: dict[int, Fraction] = {}
    for start, value, staff in (
        *(
            (s, sounding(value=n.value, ratio=times.tuplets.get(number)), n.staff)
            for number, (s, n) in enumerate(zip(times.notes, read.notes, strict=True))
        ),
        *(
            (s, sounding(value=r.value, ratio=times.rest_tuplets.get(number)), r.staff)
            for number, (s, r) in enumerate(zip(times.rests, read.rests, strict=True))
            if number not in times.filling
        ),
    ):
        reach[staff] = max(reach.get(staff, Fraction(0)), start + value)
    return reach


def _doubt_issues(
    *, given: Attributes, times: MeasureTimes, voices: MeasureVoices, pickup: bool, label: str
) -> list[ImportIssue]:
    """What the reader doubts in a measure: a time signature read by second names, a measure that
    does not add up, a voice that overlaps itself. A pickup does not add up by nature."""
    issues: list[ImportIssue] = []
    if given.reread:
        issues.append(
            ImportIssue(
                kind=IssueKind.CHANGED,
                measure=label,
                message="The time signature was read by the second likely names of its digits.",
            )
        )
    if times.doubts and not pickup:
        issues.append(
            ImportIssue(
                kind=IssueKind.CHANGED,
                measure=label,
                message=f"Check this measure: {'; '.join(times.doubts)}.",
            )
        )
    if voices.doubtful:
        issues.append(
            ImportIssue(
                kind=IssueKind.CHANGED,
                measure=label,
                message="Check the voices of this measure: one of its voices overlaps itself.",
            )
        )
    return issues


def _curve_ends(
    *,
    links: Links,
    of_head: Mapping[int, Sequence[tuple[int, int]]],
    notes: Sequence[Sequence[SourceNote]],
) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """The notes each curve of a page joins, as (measure, number in it), one pair a curve."""
    curves: list[tuple[tuple[int, int], tuple[int, int]]] = []
    for curve in links.curves:
        # of a head with two stems, the notes of one voice
        ends: list[tuple[tuple[int, int], tuple[int, int]]] = [
            (first, second)
            for first in of_head.get(curve.first, [])
            for second in of_head.get(curve.second, [])
            if notes[first[0]][first[1]].voice == notes[second[0]][second[1]].voice
        ]
        # the ends of one voice if there are such, else any, for the report
        every: list[tuple[tuple[int, int], tuple[int, int]]] = [
            (first, second)
            for first in of_head.get(curve.first, [])
            for second in of_head.get(curve.second, [])
        ]
        curves.extend((ends or every)[:1])
    return curves


def build_source_score(*, pages: Sequence[PageSymbols]) -> SourceScore:
    """Raises ``ImportRefusedError`` when no page holds a measure."""
    reading: PieceReading = read_piece(pages=pages)
    if not reading.inputs:
        raise ImportRefusedError(reason="No music was found in the file.")
    issues: list[ImportIssue] = _time_issues(reading=reading)
    measures: list[SourceMeasure] = []
    held: list[Clef | None] = [None, None]
    key: int | None = None
    bar_notes: list[list[SourceNote]] = []
    lengths_of: list[Fraction] = []
    curves: list[tuple[tuple[int, int], tuple[int, int]]] = []
    shifted: dict[int, list[tuple[int, Fraction, Fraction, int]]] = {1: [], 2: []}
    # 0 for a piece that opens with a pickup, else 1
    first_number: int = 1
    piece_voices: list[MeasureVoices] = assign_piece_voices(
        measures=reading.inputs, notes=[measure for page in reading.pages for measure in page.notes]
    )
    for page in reading.pages:
        voices: list[MeasureVoices] = piece_voices[len(measures) : len(measures) + len(page.notes)]
        # where the notes of each head of the page went, as (measure, number in it)
        of_head: dict[int, list[tuple[int, int]]] = {}
        for given, in_bar, timed, voiced, length in zip(
            page.attributes, page.notes, page.times, voices, page.lengths, strict=True
        ):
            index: int = len(measures)
            reach: dict[int, Fraction] = _reach_of(read=in_bar, times=timed)
            extent: Fraction = max(reach.values(), default=length)
            pickup: bool = index == 0 and extent < length and set(reach.values()) == {extent}
            if pickup:
                first_number = 0
            label: str = str(index + first_number)
            issues.extend(
                _doubt_issues(given=given, times=timed, voices=voiced, pickup=pickup, label=label)
            )
            beats, beat_type = given.time or DEFAULT_TIME
            keys: tuple[SourceKey, ...] = ()
            if given.fifths != key:
                key = given.fifths
                keys = (SourceKey(onset=Fraction(0), fifths=key),)
            notes: list[SourceNote]
            made: dict[int, int]
            notes, made = _notes_of(
                links=page.links,
                read=in_bar,
                times=timed,
                voices=voiced,
                length=length,
                label=label,
                issues=issues,
            )
            bar_notes.append(notes)
            # where the measure ends: a pickup before its time signature says
            lengths_of.append(extent if pickup else length)
            for number, place in sorted(made.items(), key=lambda item: notes[item[1]].onset):
                read_note: Note = in_bar.notes[number]
                of_head.setdefault(read_note.head, []).append((index, place))
                shifted[read_note.staff + 1].append(
                    (
                        index,
                        notes[place].onset,
                        notes[place].onset + notes[place].duration,
                        read_note.shift,
                    )
                )
            measures.append(
                SourceMeasure(
                    number=label,
                    index=index,
                    time=SourceTime(beats=beats, beat_type=beat_type),
                    is_implicit=pickup,
                    extent=min(extent, length),
                    notes=(),
                    clefs=tuple(
                        _clefs_of(
                            given=given,
                            read=in_bar,
                            times=timed,
                            held=held,
                            length=lengths_of[-1],
                        )
                    ),
                    keys=keys,
                    dynamics=(),
                    wedges=(),
                    tempos=(),
                    pedals=(),
                    octave_shifts=(),
                    slurs=(),
                    barlines=(),
                )
            )
        curves.extend(_curve_ends(links=page.links, of_head=of_head, notes=bar_notes))

    slurs: list[list[SourceSlur]] = _joined(
        curves=curves,
        notes=bar_notes,
        lengths=lengths_of,
        labels=[measure.number for measure in measures],
        issues=issues,
    )
    lines: list[list[SourceOctaveShift]] = _octave_shifts(shifted=shifted, measures=len(measures))
    return SourceScore(
        title=None,
        staff_count=2,
        measures=tuple(
            replace(measure, notes=tuple(notes), slurs=tuple(slurred), octave_shifts=tuple(moved))
            for measure, notes, slurred, moved in zip(
                measures, bar_notes, slurs, lines, strict=True
            )
        ),
        issues=tuple(issues),
    )
