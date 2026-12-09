"""Compare the voices of the notes read from whole pieces with their labels by which notes of a
staff and a measure are in one voice, apart for the measures of a staff that hold one voice and
those that hold more. The number a voice has does not count. The pairs of notes of different
strands are counted apart: those of one strand are in one voice by how strands are made. The rests
are counted apart too, each with the notes and rests of its staff and measure.

Besides, the wrong notes by case: in each measure with two or more voices of the file, over both
staves, the voices read are matched to the file's by the notes they share, and a note is wrong when
its voice maps to another file voice. With ``--musicxml`` the notes come straight from the score
files (the clean input), not from the pages."""

import argparse
import json
from collections import Counter
from collections.abc import Hashable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from itertools import combinations
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from omr.beam.seating import WIDTH, VoiceEnds, assign_voices, seat_measures
from omr.beam.voice_model import WEIGHTS as BEAM_WEIGHTS
from omr.dataset.labels.formats import AnnotatedPage
from omr.dataset.score_voices import (
    ScoreMeasure,
    label_fixes,
    read_score_measures,
    score_files,
)
from omr.evaluate.heads import LabelledHead, labelled_heads, read_near
from omr.evaluate.pieces import (
    LabelledPiece,
    add_page_flags,
    pages_and_networks,
    pages_by_piece,
    read_labelled_piece,
)
from omr.evaluate.voice_grading import (
    Continuity,
    GradedNote,
    broken_lines,
    kept_links,
    wrong_notes,
)
from omr.read.networks import Networks
from omr.read.piece import PieceReading
from omr.read.rules.notes import MeasureNotes
from omr.read.voices.graph import VoiceGraph, graph_of
from omr.read.voices.held import HISTORY, History
from omr.read.voices.measure_voices import MeasureVoices, place_rests
from omr.read.voices.piece_voices import assign_piece_voices
from omr.read.voices.solver import WEIGHTS as GRAPH_WEIGHTS
from omr.read.voices.solver import GraphSolver
from omr.read.voices.strands import MeasureInput, Strand, strands_of

_GROUPS: tuple[str, ...] = ("one voice on the staff", "more voices on the staff")
_REST_GROUPS: tuple[str, ...] = (
    "rests with the notes and rests of a staff with one voice",
    "rests with the notes and rests of a staff with more voices",
)
# how far a read rest may lie from the true one, in pixels of the network's page
_REST_TOLERANCE: float = 10.0
# of a page: the notes read, the beam's voices of its measures, the strand of each note numbered
# over the page and whether its stem points up
type _BeamPage = tuple[list[MeasureNotes], list[MeasureVoices], list[int], list[bool | None]]


@dataclass(slots=True)
class _Tally:
    """What one way of finding the voices got: pairs of notes by group, and by group of different
    strands, rightly in one voice, wrongly joined and wrongly parted; and the notes to count the
    wrong ones of."""

    right: Counter[str] = field(default_factory=Counter)
    joined: Counter[str] = field(default_factory=Counter)
    parted: Counter[str] = field(default_factory=Counter)
    graded: list[GradedNote] = field(default_factory=list)


def _count_pairs(
    *,
    held: Mapping[tuple[str, int], Sequence[tuple[Hashable, Hashable, Hashable]]],
    rests_held: Mapping[tuple[str, int], Sequence[tuple[Hashable, Hashable]]],
    right: Counter[str],
    joined: Counter[str],
    parted: Counter[str],
) -> None:
    """Add the pairs of a page or a piece to the counts: ``held`` the (file voice, voice read,
    strand) of each note and ``rests_held`` the (file voice, voice read) of each rest, by measure
    and staff."""
    for place, own_rests in rests_held.items():
        notes_here: list[tuple[Hashable, Hashable]] = [
            (voice, ours) for voice, ours, _ in held.get(place, [])
        ]
        group: str = _REST_GROUPS[len({voice for voice, _ in (*notes_here, *own_rests)}) > 1]
        for index, (one, own_voice) in enumerate(own_rests):
            for other, other_voice in (*notes_here, *own_rests[index + 1 :]):
                right[group] += one == other and own_voice == other_voice
                joined[group] += one != other and own_voice == other_voice
                parted[group] += one == other and own_voice != other_voice
    for own_notes in held.values():
        group = _GROUPS[len({voice for voice, _, _ in own_notes}) > 1]
        for (one, own_voice, strand), (other, other_voice, other_strand) in combinations(
            own_notes, 2
        ):
            for kind in (group, f"{group}, different strands")[: 1 + (strand != other_strand)]:
                right[kind] += one == other and own_voice == other_voice
                joined[kind] += one != other and own_voice == other_voice
                parted[kind] += one == other and own_voice != other_voice


def _graded_score(
    score: Path,
    graph_weights: Sequence[float],
    weights: Sequence[float],
    width: int,
    history: History,
    paths: int,
    lag: int,
) -> dict[
    str,
    tuple[
        dict[tuple[str, int], list[tuple[Hashable, Hashable, Hashable]]],
        dict[tuple[str, int], list[tuple[Hashable, Hashable]]],
        list[GradedNote],
    ],
]:
    """One score file seated from the start by the graph and by the beam: of each, the (file
    voice, voice read, strand) of each note and the (file voice, voice read) of each rest, by
    measure and staff, and its notes to grade."""
    measures: list[ScoreMeasure] = read_score_measures(path=score, fixes=label_fixes())
    inputs: list[MeasureInput] = [own.measure for own in measures]
    # of each way, measure by measure: the voice of each strand and of each rest (-1 for none),
    # and the line of the piece each voice is part of
    seated: dict[str, list[tuple[list[int], list[int], list[int]]]] = {"graph": [], "beam": []}
    graph: VoiceGraph = graph_of(measures=inputs)
    labels: list[list[int]] = graph.labels(
        voice_of_node=GraphSolver(graph=graph).solve(weights=graph_weights)
    )
    for measure, own in zip(inputs, labels, strict=True):
        # a line of the graph is a voice of the measure, numbered in the order it comes in
        line_of: list[int] = []
        for line in own:
            if line >= 0 and line not in line_of:
                line_of.append(line)
        voice_of: list[int] = [line_of.index(line) if line >= 0 else -1 for line in own]
        rest_voice: list[int] = place_rests(measure=measure, voice_of=voice_of)[0]
        seated["graph"].append((voice_of, rest_voice, line_of))
    for best, _, lines in seat_measures(
        measures=inputs,
        ends=VoiceEnds(),
        weights=weights,
        width=width,
        history=history,
        paths=paths,
        lag=lag,
    ):
        seated["beam"].append((best.voice_of, best.rest_voice, lines))
    found: dict[
        str,
        tuple[
            dict[tuple[str, int], list[tuple[Hashable, Hashable, Hashable]]],
            dict[tuple[str, int], list[tuple[Hashable, Hashable]]],
            list[GradedNote],
        ],
    ] = {}
    for name, own_seated in seated.items():
        held: dict[tuple[str, int], list[tuple[Hashable, Hashable, Hashable]]] = {}
        rests: dict[tuple[str, int], list[tuple[Hashable, Hashable]]] = {}
        graded: list[GradedNote] = []
        for index, (score_measure, (voice_of, rest_voice, lines)) in enumerate(
            zip(measures, own_seated, strict=True)
        ):
            for place, (strand, voice) in enumerate(
                zip(score_measure.measure.strands, voice_of, strict=True)
            ):
                # a strand left out is a voice of its own
                label: Hashable = voice if voice >= 0 else (-1 - place,)
                for truth, staff in zip(
                    score_measure.note_voices[place], score_measure.note_staves[place], strict=True
                ):
                    held.setdefault((str(index), staff), []).append((truth, label, place))
                    graded.append(
                        GradedNote(
                            piece=score,
                            measure=(score, index, score_measure.number),
                            staff=staff,
                            up=strand.up,
                            truth=truth,
                            read=label,
                            line=lines[voice] if voice >= 0 else (score, index, place),
                            pitch=strand.pitch,
                            order=(0, index),
                            strand=place,
                            start=strand.start,
                        )
                    )
            for number, ((_, staff, *_), truth, voice) in enumerate(
                zip(score_measure.measure.rests, score_measure.rest_voices, rest_voice, strict=True)
            ):
                rests.setdefault((str(index), staff), []).append(
                    (truth, voice if voice >= 0 else ("rest", number))
                )
        found[name] = (held, rests, graded)
    return found


def _grade_score_files(
    *,
    scores: Sequence[Path],
    graph_weights: Sequence[float],
    weights: Sequence[float],
    width: int,
    history: History,
    paths: int,
    lag: int,
    workers: int,
    tallies: Mapping[str, _Tally],
) -> None:
    """Seat the score files by the graph and by the beam, side by side in ``workers`` processes,
    and add what each got to ``tallies``."""
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for seatings in pool.map(
            _graded_score,
            scores,
            [graph_weights] * len(scores),
            [weights] * len(scores),
            [width] * len(scores),
            [history] * len(scores),
            [paths] * len(scores),
            [lag] * len(scores),
        ):
            for name, (score_held, score_rests, score_graded) in seatings.items():
                tally: _Tally = tallies[name]
                _count_pairs(
                    held=score_held,
                    rests_held=score_rests,
                    right=tally.right,
                    joined=tally.joined,
                    parted=tally.parted,
                )
                tally.graded.extend(score_graded)


def _beam_pages(
    *, reading: PieceReading, weights: Sequence[float], width: int, history: History
) -> list[_BeamPage]:
    """What the beam gives on each page; its voices go on from page to page."""
    ends: VoiceEnds = VoiceEnds()
    read_pages: list[_BeamPage] = []
    for item in reading.pages:
        beam_voices: list[MeasureVoices] = assign_voices(
            links=item.links,
            notes=item.notes,
            times=item.times,
            lengths=item.lengths,
            ends=ends,
            weights=weights,
            width=width,
            history=history,
        )
        # the strand of each note, numbered over the page, and whether its stem points up
        strand_of: list[int] = []
        up_of: list[bool | None] = []
        for measure, timed, length in zip(item.notes, item.times, item.lengths, strict=True):
            own_strands: list[Strand] = strands_of(
                links=item.links, read=measure, times=timed, length=length
            )
            of_note: dict[int, int] = {
                number: len(strand_of) + index
                for index, strand in enumerate(own_strands)
                for number in strand.notes
            }
            up_of_note: dict[int, bool | None] = {
                number: strand.up for strand in own_strands for number in strand.notes
            }
            # a note past the end of the measure is in no strand and gets no voice, so it is
            # graded as a voice of its own
            strand_of.extend(of_note.get(number, -1) for number in range(len(measure.notes)))
            up_of.extend(up_of_note.get(number) for number in range(len(measure.notes)))
        read_pages.append((item.notes, beam_voices, strand_of, up_of))
    return read_pages


def _file_voices(
    *, data: AnnotatedPage, heads: Mapping[int, LabelledHead]
) -> tuple[dict[int, list[tuple[int, bool | None]]], dict[int, tuple[str, int]]]:
    """The voices of the file each head is in, with whether that voice's stem points up, and the
    (measure, staff) of each head."""
    stems: dict[int, list[int]] = {
        symbol["id"]: symbol["bbox"] for symbol in data["symbols"] if symbol["class"] == "stem"
    }
    wanted: dict[int, list[tuple[int, bool | None]]] = {}
    place_of: dict[int, tuple[str, int]] = {}
    for head_id, head in heads.items():
        expected_here: list[tuple[int, bool | None]] = wanted.setdefault(head_id, [])
        for label in head.notes:
            stem: list[int] | None = (
                None if label["stem_id"] is None else stems.get(label["stem_id"])
            )
            up: bool | None = (
                None if stem is None else stem[1] + stem[3] < head.box[1] + head.box[3]
            )
            if all(voice != int(label["voice"]) for voice, _ in expected_here):
                expected_here.append((int(label["voice"]), up))
            place_of[head_id] = (label["measure"], label["staff"])
    return wanted, place_of


def _held_heads(
    *,
    folder: Path,
    path: Path,
    read: Sequence[MeasureNotes],
    voices: Sequence[MeasureVoices],
    strand_of: Sequence[int],
    up_of: Sequence[bool | None],
    heads: Mapping[int, LabelledHead],
    wanted: Mapping[int, Sequence[tuple[int, bool | None]]],
    place_of: Mapping[int, tuple[str, int]],
    given: Mapping[str, Mapping[str, Mapping[str, int]]] | None,
    graded: list[GradedNote],
) -> dict[tuple[str, int], list[tuple[Hashable, Hashable, Hashable]]]:
    """The (file voice, voice read, strand) of each labelled head's notes, by measure and staff;
    each note is also added to ``graded``. ``given`` holds another reader's voices, graded in place
    of ours."""
    placed: list[tuple[float, float, int, int, bool | None, int, int]] = [
        (note.x, note.y, voice, strand, up, line, note.midi)
        for (note, voice, line), strand, up in zip(
            (
                (note, voice, line)
                for measure, voiced in zip(read, voices, strict=True)
                for note, voice, line in zip(
                    measure.notes, voiced.notes, voiced.note_lines, strict=True
                )
            ),
            strand_of,
            up_of,
            strict=True,
        )
    ]
    spots: NDArray[np.float64] = np.array(
        [(x, y) for x, y, *_ in placed], dtype=np.float64
    ).reshape(-1, 2)

    held: dict[tuple[str, int], list[tuple[Hashable, Hashable, Hashable]]] = {}
    for head_id, expected in wanted.items():
        got: list[tuple[int, int, bool | None, int, int]] = sorted(
            {placed[number][2:] for number in read_near(spots=spots, centre=heads[head_id].centre)},
            key=lambda found: found[:2],
        )
        ups: list[bool | None] = [up for _, up in expected]
        # a head of two voices goes to the note read with the same stem; when the
        # stems do not tell them apart, in the order of the numbers. A head that was not
        # found, or got no voice, is in a voice of its own
        for index, (voice, up) in enumerate(sorted(expected, key=lambda one: one[0])):
            same: list[tuple[int, int, bool | None, int, int]] = [
                found for found in got if up is not None and ups.count(up) == 1 and found[2] == up
            ]
            ours, strand, read_up, read_line, read_midi = (
                same[0]
                if len(same) == 1
                else got[min(index, len(got) - 1)]
                if got
                else (0, 0, None, 0, 0)
            )
            own_strand: int = strand if ours else -1 - head_id
            if given is not None:
                ours = (
                    given.get(path.stem.rpartition("-")[2], {})
                    .get(str(head_id), {})
                    .get(str(voice), 0)
                )
            held.setdefault(place_of[head_id], []).append((voice, ours or -1 - head_id, own_strand))
            graded.append(
                GradedNote(
                    # measure numbers can start again within a piece
                    piece=folder,
                    measure=(folder, path.stem, place_of[head_id][0]),
                    staff=place_of[head_id][1] - 1,
                    up=read_up,
                    truth=voice,
                    read=ours or -1 - head_id,
                    line=read_line if ours else (path.stem, head_id),
                    pitch=float(read_midi),
                    order=(
                        int(path.stem.rpartition("-")[2]),
                        int(place_of[head_id][0]) if place_of[head_id][0].isdigit() else 0,
                    ),
                )
            )
    return held


def _held_rests(
    *,
    read: Sequence[MeasureNotes],
    voices: Sequence[MeasureVoices],
    data: AnnotatedPage,
    scale: tuple[float, float],
) -> dict[tuple[str, int], list[tuple[Hashable, Hashable]]]:
    """The (file voice, voice read) of each labelled rest, by measure and staff."""
    rest_boxes: dict[int, list[int]] = {
        symbol["id"]: symbol["bbox"] for symbol in data["symbols"] if symbol["class"] == "rest"
    }
    rest_spots: list[tuple[float, float, int]] = [
        (rest.x, rest.y, voice)
        for measure, voiced in zip(read, voices, strict=True)
        for rest, voice in zip(measure.rests, voiced.rests, strict=True)
    ]
    rests_held: dict[tuple[str, int], list[tuple[Hashable, Hashable]]] = {}
    for number, rest_label in enumerate(data["rests"]):
        if rest_label["rest_id"] is None:
            continue
        box: list[int] = rest_boxes[rest_label["rest_id"]]
        x: float = (box[0] + box[2]) / 2 * scale[0]
        y: float = (box[1] + box[3]) / 2 * scale[1]
        near: list[int] = [
            voice
            for rest_x, rest_y, voice in rest_spots
            if abs(rest_x - x) <= _REST_TOLERANCE and abs(rest_y - y) <= _REST_TOLERANCE
        ]
        # a rest that was not found, or got no voice, is in a voice of its own
        rests_held.setdefault((rest_label["measure"], rest_label["staff"]), []).append(
            (
                int(rest_label["voice"]),
                near[0] if near and near[0] else -1_000_000 - number,
            )
        )
    return rests_held


def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    add_page_flags(
        parser=parser,
        sources_help="page-N.npz files or folders; with --musicxml, score files or folders of them",
    )
    parser.add_argument(
        "--musicxml", action="store_true", help="read the notes from the score files themselves"
    )
    parser.add_argument(
        "--graph-weights", type=Path, help="JSON of the graph's weights, as its training writes"
    )
    parser.add_argument("--weights", type=Path, help="JSON list of the beam's weights")
    parser.add_argument(
        "--workers", type=int, default=1, help="score files seated side by side, with --musicxml"
    )
    parser.add_argument("--width", type=int, default=WIDTH, help="seatings kept, strand to strand")
    parser.add_argument(
        "--paths", type=int, default=1, help="chains of seatings kept over measures"
    )
    parser.add_argument("--lag", type=int, default=0, help="measures before a measure is settled")
    parser.add_argument("--nearness", type=float, default=Continuity().nearness)
    parser.add_argument("--alike", type=float, default=Continuity().alike, help="semitones")
    parser.add_argument("--unlike", type=float, default=Continuity().unlike, help="semitones")
    parser.add_argument("--other-staff", type=float, default=Continuity().other_staff)
    parser.add_argument(
        "--voices",
        type=Path,
        help="folder of <piece>.json giving, by page, head and file voice, the voice another"
        " reader gave the note; graded in place of ours (the rests stay ours)",
    )
    args: argparse.Namespace = parser.parse_args()
    if args.musicxml and (args.pixel_model or args.classifier or args.voices):
        parser.error("--musicxml reads the score files, not pages.")
    continuity: Continuity = Continuity(
        nearness=args.nearness, alike=args.alike, unlike=args.unlike, other_staff=args.other_staff
    )
    # a weights file holds the weights alone, or with the history settings they were learned under
    loaded: Any = json.loads(args.weights.read_text(encoding="utf-8")) if args.weights else None
    weights: list[float] = (
        list(BEAM_WEIGHTS)
        if loaded is None
        else loaded["weights"]
        if isinstance(loaded, dict)
        else loaded
    )
    history: History = History(**loaded["history"]) if isinstance(loaded, dict) else HISTORY
    graph_weights: list[float] = (
        json.loads(args.graph_weights.read_text(encoding="utf-8"))["weights"]
        if args.graph_weights
        else list(GRAPH_WEIGHTS)
    )
    # what the graph and the beam got
    tallies: dict[str, _Tally] = {"graph": _Tally(), "beam": _Tally()}
    if args.musicxml:
        scores: list[Path] = score_files(sources=args.sources)
        _grade_score_files(
            scores=scores,
            graph_weights=graph_weights,
            weights=weights,
            width=args.width,
            history=history,
            paths=args.paths,
            lag=args.lag,
            workers=args.workers,
            tallies=tallies,
        )
        _report(
            tallies=tallies,
            count=len(scores),
            output=args.output,
            continuity=continuity,
        )
        return 0
    paths: list[Path]
    networks: Networks | None
    paths, networks = pages_and_networks(parser=parser, args=args)

    pieces: dict[Path, list[Path]] = pages_by_piece(paths=paths)
    for folder, ordered in pieces.items():
        piece: LabelledPiece = read_labelled_piece(
            folder=folder, paths=ordered, networks=networks, cache=args.cache
        )
        given: dict[str, dict[str, dict[str, int]]] | None = (
            json.loads((args.voices / f"{folder.name}.json").read_text(encoding="utf-8"))
            if args.voices
            else None
        )

        read_pages: list[_BeamPage] = _beam_pages(
            reading=piece.reading, weights=weights, width=args.width, history=history
        )
        graph_voices: list[MeasureVoices] = assign_piece_voices(
            measures=piece.reading.inputs,
            notes=[measure for read, *_ in read_pages for measure in read],
            weights=graph_weights,
        )

        first: int = 0
        for path, page, (read, beam, strand_of, up_of) in zip(
            ordered, piece.pages, read_pages, strict=True
        ):
            graph: list[MeasureVoices] = graph_voices[first : first + len(read)]
            first += len(read)
            data: AnnotatedPage = piece.annotations["pages"][int(path.stem.rpartition("-")[2]) - 1]
            heads: Mapping[int, LabelledHead] = labelled_heads(page_data=data, scale=page.scale)
            wanted: dict[int, list[tuple[int, bool | None]]]
            place_of: dict[int, tuple[str, int]]
            wanted, place_of = _file_voices(data=data, heads=heads)
            for name, voices in (("graph", graph), ("beam", beam)):
                tally: _Tally = tallies[name]
                _count_pairs(
                    held=_held_heads(
                        folder=folder,
                        path=path,
                        read=read,
                        voices=voices,
                        strand_of=strand_of,
                        up_of=up_of,
                        heads=heads,
                        wanted=wanted,
                        place_of=place_of,
                        given=given,
                        graded=tally.graded,
                    ),
                    rests_held=_held_rests(read=read, voices=voices, data=data, scale=page.scale),
                    right=tally.right,
                    joined=tally.joined,
                    parted=tally.parted,
                )

    _report(
        tallies=tallies,
        count=len(pieces),
        output=args.output,
        continuity=continuity,
    )
    return 0


def _report(
    *,
    tallies: Mapping[str, _Tally],
    count: int,
    output: Path | None,
    continuity: Continuity,
) -> None:
    """Print the grades of pairs and the wrong notes by case of each way of finding the voices,
    and write them to ``output``."""
    print(f"{count} pieces")
    results: dict[str, dict[str, Any]] = {}
    for way, tally in tallies.items():
        print(way)
        right: Counter[str] = tally.right
        joined: Counter[str] = tally.joined
        parted: Counter[str] = tally.parted
        graded: list[GradedNote] = tally.graded
        for group in (
            *_GROUPS,
            *(f"{group}, different strands" for group in _GROUPS),
            *_REST_GROUPS,
        ):
            counted: int = 2 * right[group] + joined[group] + parted[group]
            if counted:
                print(
                    f"  {group}: grouping {100 * 2 * right[group] / counted:.2f}%"
                    f" (pairs rightly in one voice {right[group]},"
                    f" wrongly joined {joined[group]}, wrongly parted {parted[group]})"
                )
        wrong: dict[str, tuple[int, int]] = wrong_notes(notes=graded)
        whole: dict[str, tuple[int, int]] = wrong_notes(notes=graded, whole_piece=True)
        for title, found in (
            ("wrong notes by measure, in measures of 2 or more voices:", wrong),
            ("wrong notes over the whole piece, the lines read against the file's voices:", whole),
        ):
            print(f"  {title}")
            for case, (bad, total) in found.items():
                if total:
                    print(
                        f"    {case}: {bad} of {total} ({100 * (total - bad) / total:.2f}% right)"
                    )
        broken, weighed, errors = broken_lines(notes=graded, continuity=continuity)
        print(
            f"  lines over the barline, weighed by nearness and likeness: {broken:.1f} broken of"
            f" {weighed:.1f} ({100 * (1 - broken / max(weighed, 1e-9)):.2f}% right)"
        )
        links, (kept_weight, all_weight) = kept_links(notes=graded, continuity=continuity)
        print("  links of the file's voices, a strand to its next one, kept in one line:")
        for case, (kept, total) in links.items():
            if total:
                print(f"    {case}: {kept} of {total} ({100 * kept / total:.2f}%)")
        if all_weight:
            print(f"    all links, silence weighed less: {100 * kept_weight / all_weight:.2f}%")
        # by piece, the weakest first
        by_piece: dict[str, dict[str, float]] = {}
        for piece in sorted({note.piece for note in graded}, key=str):
            own: list[GradedNote] = [note for note in graded if note.piece == piece]
            bad, total = wrong_notes(notes=own)["all notes"]
            held, _ = kept_links(notes=own, continuity=continuity)
            kept, linked = held["all links"]
            named: str = (
                Path(str(piece)).parent.name
                if str(piece).endswith("score.musicxml")
                else Path(str(piece)).name
            )
            by_piece[named] = {
                "by measure": 100 * (total - bad) / total if total else 100.0,
                "links": 100 * kept / linked if linked else 100.0,
                "broken links": linked - kept,
            }
        if by_piece:
            print("  by piece, the most broken links first:")
            for named, grades in sorted(
                by_piece.items(), key=lambda item: -item[1]["broken links"]
            )[:10]:
                print(
                    f"    {named}: links {grades['links']:.2f}%,"
                    f" broken {grades['broken links']:.0f}, by measure {grades['by measure']:.2f}%"
                )
        for weight, piece, measure, voice in errors[:10]:
            # a score file is named by its folder, a page folder by itself; a measure by its number
            name: str = (
                Path(str(piece)).parent.name
                if str(piece).endswith("score.musicxml")
                else Path(str(piece)).name
            )
            number: object = measure[-1] if isinstance(measure, tuple) else measure
            print(f"    {weight:.2f}  {name}  measure {number}  voice {voice}")
        results[way] = {
            "right": right,
            "joined": joined,
            "parted": parted,
            "wrong notes": wrong,
            "wrong notes over the whole piece": whole,
            "lines over the barline": {"broken": broken, "of": weighed},
            "links": links,
            "links weighed": {"kept": kept_weight, "of": all_weight},
            "by piece": by_piece,
        }
    if output:
        output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
