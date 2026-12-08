"""Count how many measures are found, against the measure places MuseScore exported: from the
planes of the labels, or from what the network of pixels painted."""

import argparse
import json
from collections import Counter
from pathlib import Path

from omr.dataset.pages import LabelledPage, load_page
from omr.evaluate.pieces import add_page_flags, page_symbols, pages_and_networks
from omr.evaluate.truth import true_measures
from omr.read.networks import Networks
from omr.read.rules.links import link_page
from omr.read.rules.measures import Measure, find_measures
from omr.read.symbols import PageSymbols


def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    add_page_flags(parser=parser)
    args: argparse.Namespace = parser.parse_args()

    pages: list[Path]
    networks: Networks | None
    pages, networks = pages_and_networks(parser=parser, args=args)

    cache: Path | None = args.cache
    counts: Counter[str] = Counter()
    wrong_pages: list[str] = []
    for path in pages:
        page: LabelledPage = load_page(path=path)
        symbols: PageSymbols = page_symbols(path=path, page=page, networks=networks, cache=cache)
        found: list[Measure] = find_measures(links=link_page(symbols=symbols))

        truth: list[tuple[float, float, float]] = true_measures(path=path, page=page)
        # a found measure is a true one when its middle lies in it, one for each: a barline too
        # many leaves an extra measure, a barline too few a missed one
        taken: set[int] = set()
        for left, right, middle in truth:
            for index, measure in enumerate(found):
                if (
                    index not in taken
                    and measure.system.upper.lines[0] <= middle <= measure.system.lower.lines[-1]
                    and left < (measure.left + measure.right) / 2 < right
                ):
                    taken.add(index)
                    break
        missed: int = len(truth) - len(taken)
        extra: int = len(found) - len(taken)
        counts["pages"] += 1
        counts["pages right"] += not missed and not extra
        counts["measures"] += len(truth)
        counts["found"] += len(taken)
        counts["missed"] += missed
        counts["extra"] += extra
        if missed or extra:
            wrong_pages.append(f"{path.parents[1].name}/{path.parent.name}/{path.stem}")

    print(f"{counts['pages']} pages, {counts['pages right']} with every measure and no other")
    print(
        f"  measures {counts['measures']}: found {counts['found']}, "
        f"missed {counts['missed']}, extra {counts['extra']}"
    )
    for name in wrong_pages[:8]:
        print(f"  wrong: {name}")
    if args.output:
        args.output.write_text(
            json.dumps({**counts, "wrong_pages": wrong_pages}, indent=2) + "\n", encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
