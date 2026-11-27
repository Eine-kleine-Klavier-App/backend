from collections.abc import Sequence

from piano_app.domain.score.document.models import ScoreDocument, ScoreEntity
from piano_app.domain.score.document.models.material import Note
from piano_app.domain.score.document.models.notation import Accidental
from piano_app.domain.score.document.models.structural import Staff
from piano_app.domain.score.document.services.contexts import ContextIndex
from piano_app.domain.score.document.services.geometry import Point
from piano_app.domain.score.document.services.geometry.score_geometry import ScoreGeometry
from piano_app.domain.score.document.services.helpers import host_leaf_of
from piano_app.domain.score.document.services.indexing import EntityIndex
from piano_app.domain.score.document.services.mutation.compiler.intents import (
    ChangePitchIntent,
    MoveNoteToStaffIntent,
    PitchEditMode,
    SetAccidentalIntent,
    ShiftStaffStepsIntent,
    ShiftUnit,
)
from piano_app.domain.score.document.services.mutation.compiler.steps import (
    expect_entity,
    resolve_entities,
)
from piano_app.domain.score.document.services.mutation.instructions import (
    MutationRejectedError,
    MutationRequest,
)
from piano_app.domain.score.document.services.mutation.instructions.requests.material import (
    UpdateNotePitchRequest,
)
from piano_app.domain.score.document.services.pitch.score_pitch import ScorePitch

# the semitones above C that a pitch without an accidental sounds
_NATURAL_PITCH_CLASSES: frozenset[int] = frozenset({0, 2, 4, 5, 7, 9, 11})


class ChangePitchCompiler:
    """Compiles putting a note on another step of its staff into one update request."""

    def compile(
        self,
        *,
        document: ScoreDocument,
        intent: ChangePitchIntent,
        entities: EntityIndex,
    ) -> Sequence[MutationRequest]:
        entities_by_id: dict[str, ScoreEntity] = resolve_entities(
            entities=entities,
            entity_ids=(intent.note_id,),
        )
        note: Note = expect_entity(
            entities_by_id=entities_by_id,
            entity_id=intent.note_id,
            expected=Note,
        )

        return [
            UpdateNotePitchRequest(
                target=note,
                staff=note.staff,
                staff_step=intent.staff_step,
                accidental=note.accidental,
            )
        ]


class SetAccidentalCompiler:
    """Compiles giving a note another accidental into one update request."""

    def compile(
        self,
        *,
        document: ScoreDocument,
        intent: SetAccidentalIntent,
        entities: EntityIndex,
    ) -> Sequence[MutationRequest]:
        entities_by_id: dict[str, ScoreEntity] = resolve_entities(
            entities=entities,
            entity_ids=(intent.note_id,),
        )
        note: Note = expect_entity(
            entities_by_id=entities_by_id,
            entity_id=intent.note_id,
            expected=Note,
        )

        return [
            UpdateNotePitchRequest(
                target=note,
                staff=note.staff,
                staff_step=note.staff_step,
                accidental=intent.accidental,
            )
        ]


class MoveNoteToStaffCompiler:
    """Compiles moving a note to another staff into one update request; pitch-preserving, the
    step that sounds as before on the new staff is worked out here from the document."""

    def compile(
        self,
        *,
        document: ScoreDocument,
        intent: MoveNoteToStaffIntent,
        entities: EntityIndex,
    ) -> Sequence[MutationRequest]:
        entities_by_id: dict[str, ScoreEntity] = resolve_entities(
            entities=entities,
            entity_ids=(intent.note_id, intent.staff_id),
        )
        note: Note = expect_entity(
            entities_by_id=entities_by_id,
            entity_id=intent.note_id,
            expected=Note,
        )
        staff: Staff = expect_entity(
            entities_by_id=entities_by_id,
            entity_id=intent.staff_id,
            expected=Staff,
        )

        staff_step: int = note.staff_step
        if intent.mode is PitchEditMode.PRESERVE_PITCH:
            owner = host_leaf_of(note=note)
            if owner is None:
                raise MutationRejectedError("Only a note in a metric leaf keeps its pitch.")

            geometry: ScoreGeometry = ScoreGeometry(document=document)
            pitch: ScorePitch = ScorePitch(
                document=document,
                geometry=geometry,
                contexts=ContextIndex(document=document, geometry=geometry),
            )
            staff_step = pitch.staff_step_for(
                staff=staff,
                point=geometry.point_of(anchor=owner.anchor),
                midi_note=pitch.pitch_of(note=note).midi_note,
                accidental=note.accidental,
            )

        return [
            UpdateNotePitchRequest(
                target=note,
                staff=staff,
                staff_step=staff_step,
                accidental=note.accidental,
            )
        ]


class ShiftStaffStepsCompiler:
    """Snapshot all selected targets before tie propagation can change a later note.

    A note selected alone moves on in its direction until no other note of its chord sounds
    what it would sound. Notes selected together keep the common shift."""

    def compile(
        self, *, document: ScoreDocument, intent: ShiftStaffStepsIntent, entities: EntityIndex
    ) -> Sequence[MutationRequest]:
        if not intent.note_ids or intent.delta not in (-1, 1):
            raise MutationRejectedError("Select notes and shift them up or down by one.")
        ids: tuple[str, ...] = tuple(dict.fromkeys(intent.note_ids))
        entities_by_id: dict[str, ScoreEntity] = resolve_entities(
            entities=entities,
            entity_ids=ids,
        )
        notes: list[Note] = [
            expect_entity(entities_by_id=entities_by_id, entity_id=id, expected=Note) for id in ids
        ]

        geometry: ScoreGeometry = ScoreGeometry(document=document)
        pitch: ScorePitch = ScorePitch(
            document=document,
            geometry=geometry,
            contexts=ContextIndex(document=document, geometry=geometry),
        )

        requests: list[MutationRequest] = []
        for note in notes:
            owner = host_leaf_of(note=note)
            if owner is None:
                raise MutationRejectedError("Only a note in a metric leaf is shifted.")
            point: Point = geometry.point_of(anchor=owner.anchor)

            occupied: set[int] = set()
            if len(notes) == 1:
                for other in note.note_carrier.notes:
                    if other is not note:
                        occupied.add(pitch.pitch_of(note=other).midi_note)

            staff_step: int = note.staff_step
            accidental: Accidental = note.accidental
            if intent.unit is ShiftUnit.STAFF_STEP:
                staff_step += intent.delta
                while (
                    pitch.resolve(
                        staff=note.staff,
                        point=point,
                        staff_step=staff_step,
                        accidental=accidental,
                    ).midi_note
                    in occupied
                ):
                    staff_step += intent.delta
            else:
                midi_note: int = pitch.pitch_of(note=note).midi_note + intent.delta
                while midi_note in occupied:
                    midi_note += intent.delta

                if midi_note % 12 in _NATURAL_PITCH_CLASSES:
                    accidental = Accidental.NATURAL
                elif intent.delta > 0:
                    accidental = Accidental.SHARP
                else:
                    accidental = Accidental.FLAT
                staff_step = pitch.staff_step_for(
                    staff=note.staff,
                    point=point,
                    midi_note=midi_note,
                    accidental=accidental,
                )

            requests.append(
                UpdateNotePitchRequest(
                    target=note,
                    staff=note.staff,
                    staff_step=staff_step,
                    accidental=accidental,
                )
            )

        return requests
