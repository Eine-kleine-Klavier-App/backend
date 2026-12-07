"""Learn the weights of the voice graph (``read.voices.solver``) from the voices of score files.

The learning is a perceptron over whole pieces: each piece is solved with the weights held, and
the weights move by how the features of the file's answer differ from those of the one found, so
that the file's answer becomes the cheaper; every weight stays a cost (at most 0). The weights
taken are the mean of those after each round. ``evaluate.voices --graph-weights`` grades them."""

import argparse
import json
from collections.abc import Hashable, Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from omr.dataset.score_voices import (
    ScoreMeasure,
    label_fixes,
    read_score_measures,
    score_files,
)
from omr.read.voices.graph import graph_of
from omr.read.voices.solver import GRAPH_FEATURES, STAFF_HABIT, GraphSolver

# the weights learning starts from: the beam model's hand-set weights for the same features
START_WEIGHTS: tuple[float, ...] = (
    -1.0,
    -0.5,
    -2.0,
    -0.5,
    0.0,
    -0.5,
    -1.0,
    -0.5,
    -1.0,
    -1.0,
    -1.0,
    -0.5,
    -3.0,
    -1.0,
    0.0,
    0.0,
)
_EPOCHS: int = 10
_RATE: float = 1.0
# of each score file read in this process: the solver of its graph, the file's voice of each node,
# its measures
_LOADED: dict[Path, tuple[GraphSolver, list[Hashable | None], list[ScoreMeasure]]] = {}


def _loaded(*, path: Path) -> tuple[GraphSolver, list[Hashable | None], list[ScoreMeasure]]:
    """The solver of a score file's graph, the file's voice of each node (the one most of its
    notes are in, None for a node with no labelled note) and the measures read."""
    found = _LOADED.get(path)
    if found is None:
        measures: list[ScoreMeasure] = read_score_measures(path=path, fixes=label_fixes())
        solver: GraphSolver = GraphSolver(
            graph=graph_of(measures=[measure.measure for measure in measures])
        )
        truth: list[Hashable | None] = []
        for node in solver.graph.nodes:
            voices: list[str] = [
                voice
                for place in node.places
                for voice in measures[node.measure].note_voices[place]
            ]
            truth.append(max(sorted(set(voices)), key=voices.count) if voices else None)
        found = (solver, truth, measures)
        _LOADED[path] = found
    return found


def _differences(path: Path, weights: Sequence[float]) -> tuple[NDArray[np.float64], int]:
    """How the features of the file's answer differ from those of the one found with
    ``weights``, and the measures of the piece."""
    solver, truth, measures = _loaded(path=path)
    # the file's answer as far as the graph can give it: a voice is cut where its next strand is
    # no edge
    gold: list[int] = list(range(len(solver.graph.nodes)))
    latest: dict[Hashable, int] = {}
    for number, voice in enumerate(truth):
        if voice is None:
            continue
        earlier: int | None = latest.get(voice)
        if earlier is not None and (earlier, number) in solver.graph.edge_of:
            gold[number] = gold[earlier]
        latest[voice] = number
    found: list[int] = solver.solve(weights=weights)
    return (
        solver.features_of(voice_of_node=gold) - solver.features_of(voice_of_node=found),
        len(measures),
    )


def _train(
    *, paths: Sequence[Path], epochs: int, rate: float, workers: int, habits: bool
) -> list[float]:
    """The weights learned from the score files, ``workers`` of them solved side by side."""
    frozen: NDArray[np.bool_] = np.zeros(len(GRAPH_FEATURES), dtype=bool)
    # the habit of going over to the other staff is learned only when asked for
    frozen[STAFF_HABIT] = not habits
    weights: NDArray[np.float64] = np.where(frozen, 0.0, np.array(START_WEIGHTS))
    taken: list[NDArray[np.float64]] = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for epoch in range(epochs):
            found: list[tuple[NDArray[np.float64], int]] = list(
                pool.map(_differences, paths, [weights.tolist()] * len(paths))
            )
            difference: NDArray[np.float64] = sum(
                (own for own, _ in found), np.zeros(len(GRAPH_FEATURES))
            )
            measures: int = sum(count for _, count in found)
            # how much dearer, per measure, the file's answers are than those found
            print(
                f"epoch {epoch + 1}: the file's answers dearer by"
                f" {-float(difference @ weights) / measures:.4f} a measure",
                flush=True,
            )
            weights = np.minimum(weights + rate * difference / measures, 0.0)
            weights[frozen] = 0.0
            taken.append(weights.copy())
    return [round(float(weight), 3) for weight in np.mean(taken, axis=0)]


def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path, nargs="+", help="score files or folders of them")
    parser.add_argument("--habits", action="store_true", help="learn the staff-change habit too")
    parser.add_argument("--epochs", type=int, default=_EPOCHS)
    parser.add_argument("--rate", type=float, default=_RATE)
    parser.add_argument("--workers", type=int, default=1, help="pieces solved side by side")
    parser.add_argument("--output", type=Path, help="file for the weights learned, as JSON")
    args: argparse.Namespace = parser.parse_args()
    paths: list[Path] = score_files(sources=args.sources)
    learned: list[float] = _train(
        paths=paths,
        epochs=args.epochs,
        rate=args.rate,
        workers=args.workers,
        habits=args.habits,
    )
    for feature, weight in zip(GRAPH_FEATURES, learned, strict=True):
        print(f"  {weight:7.3f}  {feature}")
    if args.output:
        args.output.write_text(
            json.dumps({"weights": learned, "habits": args.habits}) + "\n", encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
