"""The rules run over a whole piece: from the symbols of every page to what each measure holds, the
attributes it is read with, its notes and their times, and the measure as the voices take it."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from fractions import Fraction

from omr.read.rules.attributes import BEAT_TYPES, Attributes, PageMeasures, read_attributes
from omr.read.rules.links import Links, link_page
from omr.read.rules.measures import Measure, find_measures
from omr.read.rules.notes import MeasureNotes, read_notes
from omr.read.rules.timing import MeasureTimes, bar_length, read_times
from omr.read.symbols import PageSymbols
from omr.read.voices.strands import MeasureInput, measure_inputs_of


@dataclass(frozen=True, slots=True)
class PageReading:
    """What the rules read on a page: its links and measures, and of each measure the attributes
    it is read with, its notes and their times, and its length in quarter notes."""

    links: Links
    measures: Sequence[Measure]
    attributes: list[Attributes]
    notes: list[MeasureNotes]
    times: list[MeasureTimes]
    lengths: list[Fraction]


@dataclass(frozen=True, slots=True)
class PieceReading:
    """The pages of a piece as read, each measure of the piece as the voices take it, and the time
    signatures read that the app cannot write, as (the measure, counted over the piece from 0, the
    time read); each of them gave way to the time signature before it."""

    pages: list[PageReading]
    inputs: list[MeasureInput]
    refused_times: list[tuple[int, tuple[int, int]]]


def read_piece(*, pages: Sequence[PageSymbols]) -> PieceReading:
    """The reading of the pages of one piece, in their order."""
    page_measures: list[PageMeasures] = []
    for symbols in pages:
        links: Links = link_page(symbols=symbols)
        page_measures.append(PageMeasures(measures=find_measures(links=links), links=links))
    attributes: list[Attributes] = []
    refused_times: list[tuple[int, tuple[int, int]]] = []
    time: tuple[int, int] | None = None
    for index, given in enumerate(read_attributes(pages=page_measures)):
        if given.time is not None and (given.time[0] < 1 or given.time[1] not in BEAT_TYPES):
            refused_times.append((index, given.time))
            given = replace(given, time=time)
        time = given.time
        attributes.append(given)
    # the notes and times of every page first: the voices are found over the whole piece at once
    read_pages: list[PageReading] = []
    inputs: list[MeasureInput] = []
    for page in page_measures:
        own: list[Attributes] = attributes[len(inputs) : len(inputs) + len(page.measures)]
        notes: list[MeasureNotes] = read_notes(
            links=page.links, measures=page.measures, attributes=own
        )
        times: list[MeasureTimes] = read_times(
            links=page.links, measures=page.measures, attributes=own, notes=notes
        )
        lengths: list[Fraction] = [bar_length(time=given.time) for given in own]
        inputs.extend(
            measure_inputs_of(links=page.links, notes=notes, times=times, lengths=lengths)
        )
        read_pages.append(
            PageReading(
                links=page.links,
                measures=page.measures,
                attributes=own,
                notes=notes,
                times=times,
                lengths=lengths,
            )
        )
    return PieceReading(pages=read_pages, inputs=inputs, refused_times=refused_times)
