"""Recognize a PDF of piano music into the ``SourceScore`` of the app's import. The pages are
only rasterized."""

import dataclasses
import json
from contextlib import closing
from fractions import Fraction
from typing import Any

import numpy as np
import pypdfium2 as pdfium  # type: ignore[import-untyped]
from numpy.typing import NDArray

from omr.read.networks import Networks
from omr.read.page import DPI, prepare_page
from omr.read.recognized import recognize_page
from omr.read.source_score import build_source_score
from omr.read.symbols import PageSymbols, symbols_of
from piano_app.application.contracts.importing import (
    ImportIssue,
    ImportRefusedError,
    IssueKind,
    SourceScore,
)

_MAX_PAGES: int = 60
# the longest side of a page, in points: well past A2, and some 7000 pixels at ``DPI``
_MAX_SIDE: float = 1700


def recognize_pdf(*, data: bytes, networks: Networks) -> SourceScore:
    """The source score of the PDF ``data``, its pages read one at a time; a page that cannot be
    read is an issue of the score. Raises ``ImportRefusedError`` when the PDF cannot be read."""
    pages: list[PageSymbols] = []
    issues: list[ImportIssue] = []
    try:
        document: pdfium.PdfDocument = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as error:
        raise ImportRefusedError(reason="The PDF could not be opened.") from error
    with document:
        if len(document) > _MAX_PAGES:
            raise ImportRefusedError(reason=f"A PDF of more than {_MAX_PAGES} pages is too long.")
        for number in range(len(document)):
            if max(document.get_page_size(number)) > _MAX_SIDE:
                raise ImportRefusedError(reason=f"Page {number + 1} of the PDF is too large.")
            with (
                closing(document[number]) as page,
                closing(page.render(scale=DPI / 72)) as bitmap,
                bitmap.to_pil() as picture,
            ):
                grey: NDArray[np.uint8] = np.array(picture.convert("L"))
            try:
                pages.append(
                    symbols_of(
                        recognized=recognize_page(image=prepare_page(grey=grey), networks=networks)
                    )
                )
            except ValueError as error:
                issues.append(
                    ImportIssue(
                        kind=IssueKind.SKIPPED,
                        measure=None,
                        message=f"Page {number + 1} was not read. {error}",
                    )
                )
    score: SourceScore = build_source_score(pages=pages)
    return dataclasses.replace(score, issues=(*issues, *score.issues))


def json_of(*, score: SourceScore) -> str:
    """The JSON form of a source score, as the app's import reads it."""
    return json.dumps(dataclasses.asdict(score), default=_plain)


def _plain(value: Any) -> Any:
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, frozenset):
        return sorted(value)
    raise TypeError(f"{type(value).__name__} has no JSON form.")
