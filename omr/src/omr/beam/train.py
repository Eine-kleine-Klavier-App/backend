"""Learn the weights of ``voice_model`` from the labels of the training pieces, and say whether
they group the notes into voices better than the weights held now on pieces they were not learned
from.

Each piece is scored with weights learned from all the others, by which pairs of notes of a staff
and a measure are in one voice; the number a voice has does not count. The learning seats each
staff of each measure with more than one voice as the model does, against the voice ends of its
own seating of what came before, and asks of the best seatings found, and of the best that keep
the file's grouping, which keep it: the weights are those under which these are the likeliest.
It does so again with the weights it learned, adding to what it learns from."""

import argparse
import json
import math
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations
from pathlib import Path

import numpy as np
import torch
from numpy.typing import NDArray

from omr.beam.seating import Seating, ends_after, seat, seating_numbers, staff_steps
from omr.beam.voice_model import BROKEN, FEATURES, WEIGHTS, Habits
from omr.dataset.labels.formats import ScoreAnnotations
from omr.dataset.pages import (
    SPLIT,
    LabelledPage,
    find_pages,
    label_symbols,
    load_page,
    split_part,
)
from omr.dataset.score_voices import (
    LabelFix,
    ScoreMeasure,
    label_fixes,
    read_score_measures,
    score_files,
)
from omr.evaluate.voice_grading import Continuity
from omr.read.rules.attributes import Attributes, PageMeasures, read_attributes
from omr.read.rules.links import Links, link_page
from omr.read.rules.measures import find_measures
from omr.read.rules.notes import MeasureNotes, read_notes
from omr.read.rules.timing import MeasureTimes, bar_length, read_times
from omr.read.voices.held import HISTORY, History, VoiceEnd
from omr.read.voices.strands import MeasureInput, measure_inputs_of

_HEAD_TOLERANCE: float = 6.0
_STEPS: int = 3000
_RATE: float = 0.2
# holds the weights near nothing where the data say little
_DECAY: float = 1e-3
# every feature is a cost, so a weight is learned as minus a softplus and never turns into a
# reward; each starts from this
_START: float = -0.5
# rounds of seating and learning, each with the weights of the one before
_ROUNDS: int = 3
# of the seatings that keep the file's grouping, how many are learned from
_KEEPING: int = 8
# how much a line broken over the barline weighs, unless the command line says otherwise
_CONTINUITY: Continuity = Continuity()

# of one choice: the features and broken rules of each seating, and how right each is: 0 when it
# breaks the file's grouping, less than 1 by the weight of each line it breaks over the barline
_Decision = tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]


@dataclass(frozen=True, slots=True)
class _Measure:
    """A measure, both staves, with, for each strand, the file's voices of its notes and the one
    most of them are in (None for a strand with no labelled note). The numbers only tell voices
    apart."""

    measure: MeasureInput
    note_voices: list[list[int]]
    truth: list[int | None]


def _measures_of(*, folder: Path, paths: Sequence[Path]) -> list[_Measure]:
    """The measures of a piece, in order over its pages."""
    annotations: ScoreAnnotations = json.loads(
        (folder / "annotations.json").read_text(encoding="utf-8")
    )
    pages: list[LabelledPage] = []
    found: list[PageMeasures] = []
    for path in paths:
        page: LabelledPage = load_page(path=path)
        links: Links = link_page(symbols=label_symbols(path=path, page=page))
        pages.append(page)
        found.append(PageMeasures(find_measures(links=links), links))
    attributes: Sequence[Attributes] = read_attributes(pages=found)

    measures: list[_Measure] = []
    first: int = 0
    for path, page, item in zip(paths, pages, found, strict=True):
        own: Sequence[Attributes] = attributes[first : first + len(item.measures)]
        first += len(item.measures)
        read: list[MeasureNotes] = read_notes(
            links=item.links, measures=item.measures, attributes=own
        )
        times: list[MeasureTimes] = read_times(
            links=item.links, measures=item.measures, attributes=own, notes=read
        )
        data = annotations["pages"][int(path.stem.rpartition("-")[2]) - 1]
        boxes: dict[int, list[int]] = {
            symbol["id"]: symbol["bbox"]
            for symbol in data["symbols"]
            if symbol["class"] in ("notehead", "stem")
        }
        # the centre of each labelled head, its voice, and whether that voice's stem points up
        heads: list[tuple[float, float, int, bool | None]] = []
        for label in data["notes"]:
            if label["head_id"] is None or label["duration"] == "0":
                continue
            box: list[int] = boxes[label["head_id"]]
            stem: list[int] | None = (
                None if label["stem_id"] is None else boxes.get(label["stem_id"])
            )
            heads.append(
                (
                    (box[0] + box[2]) / 2 * page.scale[0],
                    (box[1] + box[3]) / 2 * page.scale[1],
                    int(label["voice"]),
                    None if stem is None else stem[1] + stem[3] < box[1] + box[3],
                )
            )
        lengths: list[Fraction] = [bar_length(time=given.time) for given in own]
        for measure, measure_input in zip(
            read,
            measure_inputs_of(links=item.links, notes=read, times=times, lengths=lengths),
            strict=True,
        ):
            note_voices: list[list[int]] = []
            for strand in measure_input.strands:
                voices: list[int] = []
                for number in strand.notes:
                    near: list[tuple[int, bool | None]] = [
                        (voice, up)
                        for x, y, voice, up in heads
                        if abs(x - measure.notes[number].x) <= _HEAD_TOLERANCE
                        and abs(y - measure.notes[number].y) <= _HEAD_TOLERANCE
                    ]
                    # a head of two voices is in the one whose stem is the strand's
                    same: list[tuple[int, bool | None]] = [
                        found_voice for found_voice in near if found_voice[1] == strand.up
                    ]
                    voices.extend(voice for voice, _ in (same or near))
                note_voices.append(voices)
            measures.append(
                _Measure(
                    measure=measure_input,
                    note_voices=note_voices,
                    truth=[
                        max(set(held), key=held.count) if held else None for held in note_voices
                    ],
                )
            )
    return measures


def _keeps(*, voice_of: Sequence[int], truth: Sequence[int | None]) -> bool:
    """Whether a seating puts the labelled strands together exactly as the file does."""
    labelled: list[tuple[int, int]] = [
        (voice, group) for voice, group in zip(voice_of, truth, strict=True) if group is not None
    ]
    return all(
        (one_voice == other_voice) == (one == other)
        for (one_voice, one), (other_voice, other) in combinations(labelled, 2)
    )


def _piece_decisions(
    piece: Sequence[_Measure],
    weights: Sequence[float],
    continuity: Continuity,
    history: History,
) -> list[_Decision]:
    """For every measure of a piece with voices to tell apart or to go on with, where the
    seatings found are not all as right: their features, broken rules, and how right each is.
    A seating is right when it keeps the file's grouping and each voice goes on in the line that
    held its file voice the last time it sounded; a line broken weighs by ``continuity``. The
    voice ends and the lines are those of the model's own best seatings."""
    decisions: list[_Decision] = []
    ends: list[VoiceEnd] = []
    begun: int = 0
    habits: Habits = Habits()
    # of each file voice, where it sounded last: measure, line, mean pitch, staff
    last: dict[int, tuple[int, int, float, int]] = {}
    for index, measure in enumerate(piece):
        found: list[Seating] = seat(
            measure=measure.measure, ends=ends, weights=weights, history=history, habits=habits
        )
        # the mean pitch and the staff of each file voice in the measure
        pitches: dict[int, list[float]] = {}
        staves: dict[int, list[int]] = {}
        for strand, group in zip(measure.measure.strands, measure.truth, strict=True):
            if group is not None:
                pitches.setdefault(group, []).extend(chord.pitch for chord in strand.chords)
                staves.setdefault(group, []).append(strand.staff)
        if len(pitches) > 1 or any(group in last for group in pitches):
            candidates: list[Seating] = [
                *found,
                *seat(
                    measure=measure.measure,
                    ends=ends,
                    weights=weights,
                    truth=measure.truth,
                    history=history,
                    habits=habits,
                )[:_KEEPING],
            ]
            rightness: list[float] = []
            for candidate in candidates:
                right: float = float(_keeps(voice_of=candidate.voice_of, truth=measure.truth))
                for voice, continued in enumerate(candidate.continued):
                    of_voice: int | None = next(
                        (
                            truth
                            for truth, held in zip(measure.truth, candidate.voice_of, strict=True)
                            if held == voice and truth is not None
                        ),
                        None,
                    )
                    if right == 0 or of_voice is None or of_voice not in last:
                        continue
                    then, then_line, then_pitch, then_staff = last[of_voice]
                    if continued is None or ends[continued].line != then_line:
                        right *= 1 - continuity.weight(
                            silence=index - then,
                            before=then_pitch,
                            after=sum(pitches[of_voice]) / len(pitches[of_voice]),
                            same_staff=max((0, 1), key=staves[of_voice].count) == then_staff,
                        )
                rightness.append(right)
            if max(rightness) > 0 and min(rightness) < max(rightness):
                decisions.append(
                    (
                        np.array([candidate.features for candidate in candidates]),
                        np.array([BROKEN * candidate.broken for candidate in candidates]),
                        np.array(rightness),
                    )
                )
        best: Seating = found[0]
        # a confident measure adds to the piece's habits, as when the voices are read
        if len(found) == 1 or best.score - found[1].score >= history.confident:
            steps, changes = staff_steps(measure=measure.measure, seating=best, ends=ends)
            habits = Habits(crossings=habits.crossings + changes, goings=habits.goings + steps)
        # a voice is part of the line of the end it goes on from, or begins one
        lines: list[int] = []
        for continued in best.continued:
            if continued is None:
                begun += 1
                lines.append(begun)
            else:
                lines.append(ends[continued].line)
        for group, own in pitches.items():
            held: list[int] = [
                lines[voice]
                for truth, voice in zip(measure.truth, best.voice_of, strict=True)
                if truth == group and voice >= 0
            ]
            if held:
                last[group] = (
                    index,
                    max(set(held), key=held.count),
                    sum(own) / len(own),
                    max((0, 1), key=staves[group].count),
                )
        ends = ends_after(
            measure=measure.measure,
            seating=best,
            ends=ends,
            numbers=seating_numbers(measure=measure.measure, seating=best, ends=ends),
            lines=lines,
        )
    return decisions


def _learn(
    *, decisions: Sequence[_Decision], device: str, frozen: Sequence[int] = ()
) -> list[float]:
    """The weights under which the seatings that keep the file's grouping are the likeliest,
    found on ``device`` ("cuda" for the training machine's graphics card). Each weight is at most
    0: what a feature counts is a cost."""
    widest: int = max(len(features) for features, _, _ in decisions)
    features: NDArray[np.float32] = np.zeros(
        (len(decisions), widest, len(FEATURES)), dtype=np.float32
    )
    offsets: NDArray[np.float32] = np.zeros((len(decisions), widest), dtype=np.float32)
    there: NDArray[np.bool_] = np.zeros((len(decisions), widest), dtype=bool)
    right: NDArray[np.float32] = np.zeros((len(decisions), widest), dtype=np.float32)
    for number, (own, broken, keeps) in enumerate(decisions):
        features[number, : len(own)] = own
        offsets[number, : len(own)] = broken
        there[number, : len(own)] = True
        right[number, : len(own)] = keeps
    on: torch.device = torch.device(device)
    features_on: torch.Tensor = torch.from_numpy(features).to(on)
    offsets_on: torch.Tensor = torch.from_numpy(offsets).to(on)
    there_on: torch.Tensor = torch.from_numpy(there).to(on)
    right_on: torch.Tensor = torch.from_numpy(right).to(on)
    # the features left out of this build keep no weight
    kept: torch.Tensor = torch.ones(len(FEATURES), dtype=torch.float32, device=on)
    kept[list(frozen)] = 0.0
    # the weight is -softplus(raw); raw starts where the weight is _START
    raw: torch.Tensor = torch.full(
        (len(FEATURES),),
        math.log(math.expm1(-_START)),
        dtype=torch.float32,
        device=on,
    )
    weights: torch.Tensor = -torch.nn.functional.softplus(raw) * kept
    for _ in range(_STEPS):
        scores: torch.Tensor = torch.where(there_on, features_on @ weights + offsets_on, -torch.inf)
        chance: torch.Tensor = torch.softmax(scores, dim=1)
        # the chances of the right seatings alone, as the learning wants them
        wanted: torch.Tensor = chance * right_on
        wanted = wanted / wanted.sum(dim=1, keepdim=True).clamp_min(1e-30)
        rise: torch.Tensor = (
            torch.einsum("nw,nwf->f", wanted - chance, features_on) / len(decisions)
            - _DECAY * weights
        )
        # the weight falls as raw grows: d weight / d raw = -sigmoid(raw)
        raw -= _RATE * rise * torch.sigmoid(raw)
        weights = -torch.nn.functional.softplus(raw) * kept
    return [round(float(weight), 3) for weight in weights.cpu()]


def _train(
    *,
    pieces: Sequence[Sequence[_Measure]],
    workers: int = 1,
    device: str = "cpu",
    continuity: Continuity = _CONTINUITY,
    history: History = HISTORY,
    frozen: Sequence[int] = (),
) -> list[float]:
    """Seat with the weights held now and learn, then again with each round's weights, learning
    from all the choices met so far; ``workers`` pieces are seated side by side, the weights are
    fitted on ``device``."""
    weights: list[float] = [
        0.0 if number in frozen else weight for number, weight in enumerate(WEIGHTS)
    ]
    decisions: list[_Decision] = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for _ in range(_ROUNDS):
            for found in pool.map(
                _piece_decisions,
                pieces,
                [weights] * len(pieces),
                [continuity] * len(pieces),
                [history] * len(pieces),
            ):
                decisions += found
            weights = _learn(decisions=decisions, device=device, frozen=frozen)
    return weights


def _score(*, piece: Sequence[_Measure], weights: Sequence[float]) -> tuple[list[int], list[int]]:
    """Of the pairs of notes of a measure with more than one voice, and of those of them that lie
    in different strands: the pairs rightly put in one voice, those wrongly joined and those
    wrongly parted."""
    every: list[int] = [0, 0, 0]
    across: list[int] = [0, 0, 0]
    ends: list[VoiceEnd] = []
    for measure in piece:
        best: Seating = seat(measure=measure.measure, ends=ends, weights=weights)[0]
        ends = ends_after(
            measure=measure.measure,
            seating=best,
            ends=ends,
            numbers=seating_numbers(measure=measure.measure, seating=best, ends=ends),
        )
        if len({voice for own in measure.note_voices for voice in own}) < 2:
            continue
        # (true voice, ours, strand) of every note; a strand left out is a voice of its own
        notes: list[tuple[int, int, int]] = [
            (voice, -1 - number if ours < 0 else ours, number)
            for number, (own, ours) in enumerate(
                zip(measure.note_voices, best.voice_of, strict=True)
            )
            for voice in own
        ]
        for (one, ours, strand), (other, theirs, other_strand) in combinations(notes, 2):
            if one != other and ours != theirs:
                continue
            # rightly in one voice, wrongly joined, wrongly parted
            kind: int = 0 if one == other and ours == theirs else 1 if ours == theirs else 2
            every[kind] += 1
            if strand != other_strand:
                across[kind] += 1
    return every, across


def _grouping(counted: Sequence[int]) -> float:
    right, joined, parted = counted
    return 100 * 2 * right / max(1, 2 * right + joined + parted)


def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "sources",
        type=Path,
        nargs="+",
        help="page-N.npz files or folders; with --musicxml, score files or folders of them",
    )
    parser.add_argument("--exclude-font", action="append", default=[], help="font left out")
    parser.add_argument("--split", type=Path, default=SPLIT)
    parser.add_argument(
        "--musicxml",
        action="store_true",
        help="learn from the score files themselves, all of them at once, no piece left out",
    )
    parser.add_argument("--output", type=Path, help="file for the weights learned, as JSON")
    parser.add_argument("--workers", type=int, default=1, help="pieces seated side by side")
    parser.add_argument(
        "--device", choices=("cpu", "cuda", "mps"), default="cpu", help="where weights are fitted"
    )
    parser.add_argument("--nearness", type=float, default=_CONTINUITY.nearness)
    parser.add_argument("--alike", type=float, default=_CONTINUITY.alike, help="semitones")
    parser.add_argument("--unlike", type=float, default=_CONTINUITY.unlike, help="semitones")
    parser.add_argument("--other-staff", type=float, default=_CONTINUITY.other_staff)
    parser.add_argument("--window", type=int, default=HISTORY.window, help="recent measures")
    parser.add_argument("--settled", type=int, default=HISTORY.settled, help="notes to grow")
    parser.add_argument("--pull", type=int, default=HISTORY.pull, help="notes of the common figure")
    parser.add_argument("--confident", type=float, default=HISTORY.confident)
    parser.add_argument(
        "--changes", type=float, default=HISTORY.changes, help="staff changes of a new voice"
    )
    parser.add_argument(
        "--turns", type=float, default=HISTORY.turns, help="stem turns of a new voice"
    )
    parser.add_argument(
        "--linear-wait", action="store_true", help="the wait grows with the silent measures"
    )
    parser.add_argument(
        "--recent", type=int, default=HISTORY.recent, help="measures an end stays recent"
    )
    parser.add_argument(
        "--returns", type=float, default=HISTORY.returns, help="returns of a new voice"
    )
    parser.add_argument(
        "--without", type=int, nargs="*", default=[], help="features left out of the build"
    )
    args: argparse.Namespace = parser.parse_args()
    continuity: Continuity = Continuity(
        nearness=args.nearness, alike=args.alike, unlike=args.unlike, other_staff=args.other_staff
    )
    history: History = History(
        window=args.window,
        settled=args.settled,
        pull=args.pull,
        confident=args.confident,
        changes=args.changes,
        turns=args.turns,
        saturated=not args.linear_wait,
        recent=args.recent,
        returns=args.returns,
    )
    if args.musicxml:
        of_scores: list[list[_Measure]] = []
        fixes: list[LabelFix] = label_fixes()
        for score in score_files(sources=args.sources):
            # the file's voices of the piece, numbered only to tell them apart
            names: dict[str, int] = {}
            found: list[_Measure] = []
            measure: ScoreMeasure
            for measure in read_score_measures(path=score, fixes=fixes):
                note_voices: list[list[int]] = [
                    [names.setdefault(voice, len(names)) for voice in own]
                    for own in measure.note_voices
                ]
                found.append(
                    _Measure(
                        measure=measure.measure,
                        note_voices=note_voices,
                        truth=[
                            max(set(held), key=held.count) if held else None for held in note_voices
                        ],
                    )
                )
            of_scores.append(found)
            print(f"{score.parent.name}/{score.name} read", flush=True)
        learned: list[float] = _train(
            pieces=of_scores,
            workers=args.workers,
            device=args.device,
            continuity=continuity,
            history=history,
            frozen=args.without,
        )
        print(f"weights from all scores: {learned}")
        for feature, weight in zip(FEATURES, learned, strict=True):
            print(f"  {weight:7.3f}  {feature}")
        if args.output:
            # the weights with the settings they were learned under, for the grading to take
            args.output.write_text(
                json.dumps(
                    {
                        "weights": learned,
                        "history": {
                            "window": history.window,
                            "settled": history.settled,
                            "pull": history.pull,
                            "confident": history.confident,
                            "changes": history.changes,
                            "turns": history.turns,
                            "saturated": history.saturated,
                            "recent": history.recent,
                            "returns": history.returns,
                        },
                    }
                )
                + "\n",
                encoding="utf-8",
            )
        return 0
    try:
        paths: list[Path] = find_pages(
            sources=args.sources,
            excluded_fonts=args.exclude_font,
            pieces=split_part(split=args.split, part="train"),
        )
    except ValueError as error:
        parser.error(str(error))
    pieces: dict[Path, list[Path]] = {}
    for path in paths:
        pieces.setdefault(path.parent, []).append(path)
    of_pieces: dict[Path, list[_Measure]] = {
        folder: _measures_of(
            folder=folder,
            paths=sorted(own, key=lambda item: int(item.stem.rpartition("-")[2])),
        )
        for folder, own in pieces.items()
    }

    # all pairs, then the pairs of different strands, for the weights held now and those learned
    totals: dict[str, tuple[list[int], list[int]]] = {}
    for held_out, own_measures in of_pieces.items():
        learned = _train(
            pieces=[found for folder, found in of_pieces.items() if folder != held_out],
            workers=args.workers,
            device=args.device,
            continuity=continuity,
        )
        for name, used in (("weights held now", WEIGHTS), ("learned on the others", learned)):
            counted: tuple[list[int], list[int]] = _score(piece=own_measures, weights=used)
            total: tuple[list[int], list[int]] = totals.setdefault(name, ([0, 0, 0], [0, 0, 0]))
            for into, count in zip(total, counted, strict=True):
                for index, value in enumerate(count):
                    into[index] += value
        print(f"{held_out.name[:40]:40s} done", flush=True)
    for name, (every, across) in totals.items():
        print(
            f"{name}: grouping of all pairs {_grouping(every):.2f} {every},"
            f" of pairs of different strands {_grouping(across):.2f} {across}"
        )
    final: list[float] = _train(
        pieces=list(of_pieces.values()), workers=args.workers, device=args.device
    )
    print(f"weights from all pieces: {final}")
    for feature, weight in zip(FEATURES, final, strict=True):
        print(f"  {weight:7.3f}  {feature}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
