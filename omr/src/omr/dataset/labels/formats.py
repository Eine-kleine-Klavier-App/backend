"""The shapes of annotations.json, for the writers and the readers alike."""

from enum import StrEnum
from typing import NotRequired, TypedDict

# "class" is a keyword, so this one cannot be written as a class body
SymbolLabel = TypedDict(
    "SymbolLabel",
    {
        "id": int,
        "class": str,
        "bbox": list[int],
        "rest_type": NotRequired[str | None],
        "is_measure_rest": NotRequired[bool],
    },
)


class NoteLabel(TypedDict):
    """A note of the score with the symbols that draw it on the page."""

    measure: str
    voice: str
    staff: int
    onset: str
    duration: str
    pitch: tuple[str, str, str]
    head_id: int | None
    stem_id: int | None


class RestLabel(TypedDict):
    """A rest of the score with the symbol that draws it; a rest the score does not draw has
    none."""

    measure: str
    voice: str
    staff: int
    onset: str
    duration: str
    rest_id: int | None
    printed: bool


class IssueReason(StrEnum):
    MISSING_NOTEHEAD = "missing_notehead"
    AMBIGUOUS_NOTEHEAD = "ambiguous_notehead"
    MISSING_STEM = "missing_stem"
    AMBIGUOUS_STEM = "ambiguous_stem"
    UNSUPPORTED_STEM = "unsupported_stem"
    MISSING_REST = "missing_rest"
    AMBIGUOUS_REST = "ambiguous_rest"
    CONFLICTING_REST_TYPES = "conflicting_rest_types"


class AnnotationIssue(TypedDict):
    """A note or a rest that could not be tied to its symbols; a rest has no note fields."""

    measure: str
    voice: str
    staff: int
    reason: IssueReason
    onset: NotRequired[str]
    duration: NotRequired[str]
    pitch: NotRequired[tuple[str, str, str]]
    head_id: NotRequired[int | None]
    stem_id: NotRequired[int | None]


class SignLabel(TypedDict):
    """A sign of a known kind: its layer, what it is and its box in page pixels."""

    layer: str
    kind: str
    bbox: list[int]


class AnnotatedPage(TypedDict):
    image: str
    width: int
    height: int
    symbols: list[SymbolLabel]
    notes: list[NoteLabel]
    rests: list[RestLabel]
    signs: list[SignLabel]


class ScoreAnnotations(TypedDict):
    dpi: int
    pages: list[AnnotatedPage]
    issues: list[AnnotationIssue]
