"""The voices of a whole piece as MusicXML writes them: the cheapest answer of the piece's graph,
numbered and with its rests placed, measure by measure."""

from collections.abc import Sequence
from itertools import pairwise

from omr.read.rules.notes import MeasureNotes
from omr.read.voices.graph import VoiceGraph, graph_of
from omr.read.voices.measure_voices import MeasureVoices, give_number, numbers_of, place_rests
from omr.read.voices.solver import WEIGHTS, GraphSolver
from omr.read.voices.strands import MeasureInput


def assign_piece_voices(
    *,
    measures: Sequence[MeasureInput],
    notes: Sequence[MeasureNotes],
    weights: Sequence[float] = WEIGHTS,
) -> list[MeasureVoices]:
    """The voices of each measure of the whole piece; ``notes`` are what each measure read. Each
    path of the graph is a line of the piece. In a measure its voice is numbered as a seating's
    voice is, and its rests placed the same way; a voice that holds the end of a tie from the
    measure before keeps the number its line had there."""
    graph: VoiceGraph = graph_of(measures=measures)
    labels: list[list[int]] = graph.labels(
        voice_of_node=GraphSolver(graph=graph).solve(weights=weights)
    )
    result: list[MeasureVoices] = []
    # the number of each line in the measure before
    numbered: dict[int, int] = {}
    for index, (measure, read, own) in enumerate(zip(measures, notes, labels, strict=True)):
        # the voices of the measure, in the order their lines first come in it
        voice_of_line: dict[int, int] = {}
        for line in own:
            if line >= 0:
                voice_of_line.setdefault(line, len(voice_of_line))
        voice_of: list[int] = [voice_of_line[line] if line >= 0 else -1 for line in own]
        rest_voice: list[int] = place_rests(measure=measure, voice_of=voice_of)[0]
        numbers: list[int] = numbers_of(measure=measure, voice_of=voice_of, rest_voice=rest_voice)
        tied: frozenset[int] = (
            frozenset().union(*measures[index - 1].ties_out) if index else frozenset()
        )
        for line, voice in voice_of_line.items():
            number: int = numbered.get(line, 0)
            holds_tie: bool = any(
                tied & frozenset(strand.notes)
                for strand, held in zip(measure.strands, voice_of, strict=True)
                if held == voice
            )
            if holds_tie:
                give_number(numbers=numbers, voice=voice, number=number)
        numbered = {line: numbers[voice] for line, voice in voice_of_line.items()}

        note_voices: list[int] = [0] * len(read.notes)
        note_lines: list[int] = [0] * len(read.notes)
        rest_voices: list[int] = [0] * len(read.rests)
        for strand, voice, line in zip(measure.strands, voice_of, own, strict=True):
            if voice < 0:
                continue
            for number in strand.notes:
                note_voices[number] = numbers[voice]
                note_lines[number] = line + 1
            for number in strand.rests:
                rest_voices[number] = numbers[voice]
        for (number, *_), voice in zip(measure.rests, rest_voice, strict=True):
            if voice >= 0:
                rest_voices[number] = numbers[voice]
        doubtful: bool = any(
            later.start < earlier.end
            for strand in measure.strands
            for earlier, later in pairwise(strand.chords)
        )
        result.append(
            MeasureVoices(
                notes=tuple(note_voices),
                rests=tuple(rest_voices),
                doubtful=doubtful,
                note_lines=tuple(note_lines),
            )
        )
    return result
