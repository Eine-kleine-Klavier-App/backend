"""The measures of a score file as the voice seating takes them, with the file's voices beside them:
the clean input the voices are trained and graded on.

What the seating gets is what a page shows: pitches, starts, lengths, staves, stems, beams, ties and
the visible rests. Hidden notes and rests are left out, as the page has none of them; a grace note
goes with the chord it is attached to, adding nothing to its pitch or length. The file's voices are
never seated on; MusicXML writes a beam inside a voice, so a beam is followed in its voice, as the
page follows it along its stroke."""

import json
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path

from omr.dataset.labels.score_notes import ScoreNote, ScoreRest, read_chords, read_rests
from omr.read.rules.notes import SEMITONES
from omr.read.rules.timing import bar_length
from omr.read.voices.strands import (
    Chord,
    MeasureInput,
    PlacedChord,
    Strand,
    gather_strands,
    input_of_measure,
)

# in tenths of a staff space: a staff's height, and how far its middle line is below its top one
_STAFF_HEIGHT: int = 40
_MIDDLE_LINE: int = 20
# the reviewed list of the files' label errors
# in the project's data folder, beside src/
_LABEL_FIXES: Path = Path(__file__).parents[3] / "data" / "label_fixes.json"


@dataclass(frozen=True, slots=True)
class ScoreMeasure:
    """One measure of a score file as the seating takes it, with the file's voice and the staff of
    each note of each strand, and the file's voice of each rest left to the seating. A voice is
    named by its part and its number, so the voices of two parts stay apart."""

    number: str
    measure: MeasureInput
    note_voices: list[list[str]]
    note_staves: list[list[int]]
    rest_voices: list[str]


@dataclass(frozen=True, slots=True)
class LabelFix:
    """A label error of a file, confirmed by a person: in measure ``measure`` of ``piece`` the
    file's voice ``voice`` is counted as ``becomes``. ``notes`` are what the voice holds there, each
    its start and MIDI pitch, so an entry that no longer fits its file stops the reading."""

    piece: str
    measure: str
    voice: str
    becomes: str
    notes: tuple[tuple[Fraction, int], ...]
    reason: str


@dataclass(frozen=True, slots=True)
class _Note:
    """A note of a measure as the seating takes it, with the file's voice kept apart; ``chord`` is
    the number of the file's chord it belongs to, ``beam`` the beam it stands under."""

    score: ScoreNote
    staff: int
    voice: str
    midi: int
    chord: int
    beam: int | None
    tuplet: int | None
    # a grace note, which goes with the chord it is attached to
    grace: bool = False


@dataclass(frozen=True, slots=True)
class _Rest:
    score: ScoreRest
    staff: int
    voice: str
    height: float
    tuplet: int | None = None


def score_files(*, sources: Sequence[Path]) -> list[Path]:
    """The score files given: a file as it is, a folder by every ``.musicxml`` file in it or in
    the folders below it."""
    found: list[Path] = []
    for source in sources:
        found.extend([source] if source.is_file() else sorted(source.rglob("*.musicxml")))
    return found


def label_fixes(*, path: Path = _LABEL_FIXES) -> list[LabelFix]:
    """The reviewed label errors of the files."""
    return [
        LabelFix(
            piece=entry["piece"],
            measure=entry["measure"],
            voice=entry["voice"],
            becomes=entry["becomes"],
            notes=tuple((Fraction(onset), int(midi)) for onset, midi in entry["notes"]),
            reason=entry["reason"],
        )
        for entry in json.loads(path.read_text(encoding="utf-8"))
    ]


def _read_measures(
    *, path: Path, measures_of_parts: Sequence[Sequence[ET.Element]]
) -> tuple[
    list[list[_Note]], list[list[_Rest]], list[list[tuple[Fraction, str, str]]], list[Fraction]
]:
    """The notes and rests of each measure in the order the file gives them, numbered by chord and
    beam; the tuplet markers of the notes and rests the page does not draw; and the length of each
    measure by its time signature."""
    # what each measure holds
    measure_notes: list[list[_Note]] = []
    measure_rests: list[list[_Rest]] = []
    measure_markers: list[list[tuple[Fraction, str, str]]] = []
    lengths: list[Fraction] = []
    divisions: list[int] = [1] * len(measures_of_parts)
    time: tuple[int, int] | None = None
    # how far below the upper staff's top line the lower one's stands, in tenths
    lower_top: float = _STAFF_HEIGHT
    open_beams: dict[str, int] = {}
    beams: int = 0
    chords: int = 0
    for index in range(len(measures_of_parts[0])):
        notes: list[_Note] = []
        rests: list[_Rest] = []
        for part_number, measures in enumerate(measures_of_parts):
            measure: ET.Element = measures[index]
            divisions[part_number] = int(
                measure.findtext("attributes/divisions", str(divisions[part_number]))
            )
            beats: str | None = measure.findtext("attributes/time/beats")
            beat_type: str | None = measure.findtext("attributes/time/beat-type")
            if part_number == 0 and beats and beat_type and beats.isdigit():
                time = (int(beats), int(beat_type))
            distance: str | None = measure.findtext(
                "print/staff-layout[@number='2']/staff-distance"
            )
            if part_number == 0 and distance is not None:
                lower_top = _STAFF_HEIGHT + float(distance)
            # the grace notes of each voice waiting for the chord they are attached to
            graces: dict[str, list[ScoreNote]] = {}
            # the tuplet markers of the notes and rests the page does not draw, to follow the
            # tuplets
            hidden_markers: list[tuple[Fraction, str, str]] = []
            for chord in read_chords(measure=measure, divisions=divisions[part_number]):
                chords += 1
                for score in chord:
                    voice: str = f"{part_number + 1}:{score.voice}"
                    if score.duration == 0:
                        if not score.hidden_head:
                            graces.setdefault(voice, []).append(score)
                        continue
                    if score.beam == "begin":
                        beams += 1
                        open_beams[voice] = beams
                    beam: int | None = open_beams.get(voice) if score.beam is not None else None
                    if score.beam == "end":
                        open_beams.pop(voice, None)
                    # a note drawn without a head is left out; its beam and tuplet markers stay
                    if score.hidden_head:
                        if score.tuplet is not None:
                            hidden_markers.append((score.onset, voice, score.tuplet))
                        continue
                    for grace in graces.pop(voice, []):
                        grace_step, grace_alter, grace_octave = grace.pitch
                        notes.append(
                            _Note(
                                score=grace,
                                staff=grace.staff - 1
                                if len(measures_of_parts) == 1
                                else part_number,
                                voice=voice,
                                midi=12 * (int(grace_octave) + 1)
                                + SEMITONES[grace_step]
                                + int(grace_alter),
                                chord=chords,
                                beam=None,
                                tuplet=None,
                                grace=True,
                            )
                        )
                    step, alter, octave = score.pitch
                    notes.append(
                        _Note(
                            score=score,
                            staff=score.staff - 1 if len(measures_of_parts) == 1 else part_number,
                            voice=voice,
                            midi=12 * (int(octave) + 1) + SEMITONES[step] + int(alter),
                            chord=chords,
                            beam=beam,
                            tuplet=None,
                        )
                    )
            for rest in read_rests(measure=measure, divisions=divisions[part_number]):
                if not rest.printed:
                    if rest.tuplet is not None:
                        hidden_markers.append(
                            (rest.onset, f"{part_number + 1}:{rest.voice}", rest.tuplet)
                        )
                    continue
                staff: int = rest.staff - 1 if len(measures_of_parts) == 1 else part_number
                # MuseScore counts a rest's height from the top line of the part's upper staff
                top: float = lower_top if staff == 1 and len(measures_of_parts) == 1 else 0.0
                rests.append(
                    _Rest(
                        score=rest,
                        staff=staff,
                        voice=f"{part_number + 1}:{rest.voice}",
                        height=0.0
                        if rest.layout_position is None
                        else (rest.layout_position[1] + top + _MIDDLE_LINE) / 10,
                    )
                )
        if any(note.staff not in (0, 1) for note in notes):
            raise ValueError(f"{path.name} has a note on a third staff.")
        measure_notes.append(notes)
        measure_rests.append(rests)
        measure_markers.append(hidden_markers)
        lengths.append(bar_length(time=time))
    return measure_notes, measure_rests, measure_markers, lengths


def _mark_tuplets(
    *,
    measure_notes: Sequence[Sequence[_Note]],
    measure_rests: Sequence[Sequence[_Rest]],
    measure_markers: Sequence[Sequence[tuple[Fraction, str, str]]],
) -> tuple[list[list[_Note]], list[list[_Rest]]]:
    """The notes and rests of each measure with the number of the tuplet each is in, counted over
    the piece."""
    open_tuplets: dict[str, int] = {}
    tuplets: int = 0
    marked_notes: list[list[_Note]] = []
    marked_rests: list[list[_Rest]] = []
    for notes, rests, hidden_markers in zip(
        measure_notes, measure_rests, measure_markers, strict=True
    ):
        # a tuplet holds what its voice sounds from the note or rest that opens it to the one that
        # closes it, rests and hidden rests included
        events: list[tuple[Fraction, str, int, str | None]] = [
            *(
                (note.score.onset, note.voice, number, note.score.tuplet)
                for number, note in enumerate(notes)
            ),
            *(
                (rest.score.onset, rest.voice, -1 - number, rest.score.tuplet)
                for number, rest in enumerate(rests)
            ),
            *(
                (onset, voice, len(notes) + len(rests), marker)
                for onset, voice, marker in hidden_markers
            ),
        ]
        note_tuplets: dict[int, int] = {}
        rest_tuplets: dict[int, int] = {}
        # at one start, the marker that opens a tuplet first and the one that closes it last
        for _, voice, number, marker in sorted(
            events,
            key=lambda event: (
                event[1],
                event[0],
                0 if event[3] == "start" else 2 if event[3] else 1,
            ),
        ):
            if marker == "start":
                tuplets += 1
                open_tuplets[voice] = tuplets
            if voice in open_tuplets:
                if 0 <= number < len(notes):
                    note_tuplets[number] = open_tuplets[voice]
                elif number < 0:
                    rest_tuplets[-1 - number] = open_tuplets[voice]
            if marker == "stop":
                open_tuplets.pop(voice, None)
        marked_notes.append(
            [replace(note, tuplet=note_tuplets.get(number)) for number, note in enumerate(notes)]
        )
        marked_rests.append(
            [replace(rest, tuplet=rest_tuplets.get(number)) for number, rest in enumerate(rests)]
        )
    return marked_notes, marked_rests


def _slurs_of(
    *, measure_notes: Sequence[Sequence[_Note]]
) -> tuple[list[list[tuple[int, int]]], list[list[tuple[int, int]]]]:
    """The phrasing slurs of each measure, and those into the next, as (note, note)."""
    slurs_in: list[list[tuple[int, int]]] = [[] for _ in measure_notes]
    slurs_on: list[list[tuple[int, int]]] = [[] for _ in measure_notes]
    open_slurs: dict[tuple[str, str], tuple[int, int]] = {}
    for index, notes in enumerate(measure_notes):
        for number, note in enumerate(notes):
            for kind, slur_number in note.score.slurs:
                key: tuple[str, str] = (note.voice.partition(":")[0], slur_number)
                if kind == "start":
                    open_slurs[key] = (index, number)
                elif kind == "stop" and key in open_slurs:
                    begun_in, begun_at = open_slurs.pop(key)
                    if begun_in == index:
                        slurs_in[index].append((begun_at, number))
                    elif begun_in == index - 1:
                        slurs_on[begun_in].append((begun_at, number))
    return slurs_in, slurs_on


def _placed_chords(*, notes: Sequence[_Note]) -> list[PlacedChord]:
    """The chords of a measure, its grace notes with the chord each is attached to."""
    # the notes of one stem; a note without a stem is a chord of its own, which the seating may
    # join to another that starts with it and is as long
    grouped: dict[tuple[int | None, int, Fraction, Fraction], list[int]] = {}
    key_of_chord: dict[int, tuple[int | None, int, Fraction, Fraction]] = {}
    for number, note in enumerate(notes):
        if note.grace:
            continue
        stemmed: bool = note.score.stem in ("up", "down")
        group_key: tuple[int | None, int, Fraction, Fraction] = (
            (note.chord, 0, Fraction(0), Fraction(0))
            if stemmed
            else (None, number, note.score.onset, note.score.duration)
        )
        key_of_chord.setdefault(note.chord, group_key)
        grouped.setdefault(group_key, []).append(number)
    # a grace note goes with the chord it is attached to
    for number, note in enumerate(notes):
        if note.grace and note.chord in key_of_chord:
            grouped[key_of_chord[note.chord]].append(number)
    placed: list[PlacedChord] = []
    for (group, *_), members in sorted(
        grouped.items(), key=lambda item: notes[item[1][0]].score.onset
    ):
        first: _Note = notes[members[0]]
        # the chord's own notes, its grace notes left out
        sounding: list[int] = [member for member in members if not notes[member].grace]
        placed.append(
            PlacedChord(
                chord=Chord(
                    start=first.score.onset,
                    end=first.score.onset + first.score.duration,
                    pitch=sum(notes[member].midi for member in sounding) / len(sounding),
                    size=len(sounding),
                    low=min(notes[member].midi for member in sounding),
                    high=max(notes[member].midi for member in sounding),
                ),
                notes=tuple(members),
                staves=tuple(notes[member].staff for member in members),
                up=None if group is None else first.score.stem == "up",
                beam=next(
                    (notes[member].beam for member in members if notes[member].beam),
                    None,
                ),
                tuplet=next(
                    (notes[member].tuplet for member in members if notes[member].tuplet),
                    None,
                ),
            )
        )
    return placed


def _ties_of(
    *, notes: Sequence[_Note], following: Sequence[_Note], length: Fraction
) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """The ties of a measure, as (note, note), and those into the next measure, as (note, note of
    the next)."""
    # a tie joins a note to one of its pitch that starts as it ends, in the measure or at the
    # start of the next one
    ties: list[tuple[int, int]] = []
    ties_out: list[tuple[int, int]] = []
    for number, note in enumerate(notes):
        if not note.score.tie_start:
            continue
        end: Fraction = note.score.onset + note.score.duration
        here: int | None = next(
            (
                other
                for other, after in enumerate(notes)
                if after.score.tie_stop and after.midi == note.midi and after.score.onset == end
            ),
            None,
        )
        if here is not None:
            ties.append((number, here))
            continue
        there: int | None = next(
            (
                other
                for other, after in enumerate(following)
                if after.score.tie_stop and after.midi == note.midi and after.score.onset == 0
            ),
            None,
        )
        if there is not None and end == length:
            ties_out.append((number, there))
    return ties, ties_out


def read_score_measures(*, path: Path, fixes: Sequence[LabelFix] = ()) -> list[ScoreMeasure]:
    """The measures of a MusicXML file of one part on two staves, or of two parts of one staff each
    (the first part is the upper staff). The file's voices are read with ``fixes`` of this piece
    applied; one whose notes are not found in its measure is an error. A note or rest that does
    not fit in the length of its measure by the time signature is left out."""
    # the name the piece goes by in the fixes: its folder for an exported ``score.musicxml``, its
    # folder and name for a file among others
    piece: str = path.parent.name if path.stem == "score" else f"{path.parent.name}/{path.stem}"
    own: list[LabelFix] = [fix for fix in fixes if fix.piece == piece]
    applied: set[LabelFix] = set()
    root: ET.Element = ET.parse(path).getroot()
    parts: list[ET.Element] = root.findall("part")
    if len(parts) not in (1, 2):
        raise ValueError(f"{path.name} has {len(parts)} parts; one or two are expected.")
    measures_of_parts: list[list[ET.Element]] = [part.findall("measure") for part in parts]
    if len({len(measures) for measures in measures_of_parts}) != 1:
        raise ValueError(f"The parts of {path.name} hold different numbers of measures.")

    measure_notes: list[list[_Note]]
    measure_rests: list[list[_Rest]]
    measure_markers: list[list[tuple[Fraction, str, str]]]
    lengths: list[Fraction]
    measure_notes, measure_rests, measure_markers, lengths = _read_measures(
        path=path, measures_of_parts=measures_of_parts
    )
    marked_notes: list[list[_Note]]
    marked_rests: list[list[_Rest]]
    marked_notes, marked_rests = _mark_tuplets(
        measure_notes=measure_notes, measure_rests=measure_rests, measure_markers=measure_markers
    )
    # in the order of their start, staff and height; what does not fit in the length of the measure
    # is not read: a cadenza's run past it
    measure_notes = [
        sorted(
            (
                note
                for note in notes
                if note.score.onset < length and note.score.onset + note.score.duration <= length
            ),
            key=lambda note: (note.score.onset, note.staff, -note.midi),
        )
        for notes, length in zip(marked_notes, lengths, strict=True)
    ]
    measure_rests = [
        sorted(
            (
                rest
                for rest in rests
                if rest.score.is_measure_rest or rest.score.onset + rest.score.duration <= length
            ),
            key=lambda rest: (rest.score.onset, rest.staff),
        )
        for rests, length in zip(marked_rests, lengths, strict=True)
    ]
    slurs_in: list[list[tuple[int, int]]]
    slurs_on: list[list[tuple[int, int]]]
    slurs_in, slurs_on = _slurs_of(measure_notes=measure_notes)
    result: list[ScoreMeasure] = []
    for index, (notes, rests, length) in enumerate(
        zip(measure_notes, measure_rests, lengths, strict=True)
    ):
        following: list[_Note] = measure_notes[index + 1] if index + 1 < len(measure_notes) else []
        placed: list[PlacedChord] = _placed_chords(notes=notes)
        rest_spans: list[tuple[int, int, Fraction, Fraction, float]] = [
            (
                number,
                rest.staff,
                rest.score.onset,
                rest.score.onset + (length if rest.score.is_measure_rest else rest.score.duration),
                rest.height,
            )
            for number, rest in enumerate(rests)
        ]
        ties: list[tuple[int, int]]
        ties_out: list[tuple[int, int]]
        ties, ties_out = _ties_of(notes=notes, following=following, length=length)
        strands: list[Strand] = gather_strands(
            chords=placed,
            rests=[span[:4] for span in rest_spans],
            rest_tuplets={
                number: rest.tuplet for number, rest in enumerate(rests) if rest.tuplet is not None
            },
        )
        measure_input: MeasureInput = input_of_measure(
            strands=strands,
            starts=[note.score.onset for note in notes],
            rests=rest_spans,
            ties=ties,
            ties_out=ties_out,
            length=length,
            slurs=slurs_in[index],
            slurs_out=slurs_on[index],
            # a beam or a tuplet open at the barline goes on in the next measure
            bound_out=[
                (here, there)
                for here, note in enumerate(notes)
                for there, after in enumerate(following)
                if (note.beam is not None and note.beam == after.beam)
                or (note.tuplet is not None and note.tuplet == after.tuplet)
            ],
        )
        label: str = measures_of_parts[0][index].get("number", str(index + 1))
        renamed: dict[str, str] = {}
        for fix in own:
            held: list[tuple[Fraction, int]] = sorted(
                (note.score.onset, note.midi) for note in notes if note.voice == fix.voice
            )
            if fix.measure == label and held == sorted(fix.notes):
                renamed[fix.voice] = fix.becomes
                applied.add(fix)
        result.append(
            ScoreMeasure(
                number=label,
                measure=measure_input,
                note_voices=[
                    [
                        renamed.get(notes[number].voice, notes[number].voice)
                        for number in strand.notes
                    ]
                    for strand in measure_input.strands
                ],
                note_staves=[
                    [notes[number].staff for number in strand.notes]
                    for strand in measure_input.strands
                ],
                rest_voices=[
                    renamed.get(rests[number].voice, rests[number].voice)
                    for number, *_ in measure_input.rests
                ],
            )
        )
    for fix in own:
        if fix not in applied:
            raise ValueError(
                f"{path}: the label fix of measure {fix.measure}, voice {fix.voice} finds none of"
                " its notes there."
            )
    return result
