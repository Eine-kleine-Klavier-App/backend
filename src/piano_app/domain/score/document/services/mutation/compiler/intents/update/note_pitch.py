from dataclasses import dataclass
from enum import StrEnum

from piano_app.domain.score.document.models.notation import Accidental
from piano_app.domain.score.document.services.mutation.compiler.base import EditIntent
from piano_app.domain.score.document.services.mutation.compiler.intents.context.mode import (
    PitchEditMode,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ChangePitchIntent(EditIntent):
    """Put a note on another step of its staff; the accidental stays. The notes it is tied to
    follow."""

    note_id: str
    staff_step: int


@dataclass(frozen=True, slots=True, kw_only=True)
class SetAccidentalIntent(EditIntent):
    """Give a note another accidental; it stays on its step, so it sounds different. The notes
    it is tied to follow."""

    note_id: str
    accidental: Accidental


@dataclass(frozen=True, slots=True, kw_only=True)
class MoveNoteToStaffIntent(EditIntent):
    """Move a note to another staff: pitch-preserving it takes the step that sounds as before,
    step-preserving it keeps its step and sounds different, and the notes it is tied to
    follow."""

    note_id: str
    staff_id: str
    mode: PitchEditMode


class ShiftUnit(StrEnum):
    """How far one step of a relative shift moves a note."""

    # to the next sounding pitch; the spelling follows the direction
    SEMITONE = "semitone"
    # to the next staff step; the accidental stays
    STAFF_STEP = "staff_step"


@dataclass(frozen=True, slots=True, kw_only=True)
class ShiftStaffStepsIntent(EditIntent):
    """Shift selected notes up or down by one unit in one gesture. A note selected alone moves
    on past the pitches the other notes of its chord hold."""

    note_ids: tuple[str, ...]
    delta: int
    unit: ShiftUnit = ShiftUnit.SEMITONE
