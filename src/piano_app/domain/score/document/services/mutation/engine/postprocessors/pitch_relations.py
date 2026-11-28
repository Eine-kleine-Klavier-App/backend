from collections.abc import Sequence

from piano_app.domain.score.document.models import ScoreDocument
from piano_app.domain.score.document.models.material import Carrier, NoteCarrier
from piano_app.domain.score.document.models.relations import Tie
from piano_app.domain.score.document.services.geometry.score_geometry import ScoreGeometry
from piano_app.domain.score.document.services.helpers import iter_leaves
from piano_app.domain.score.document.services.mutation.instructions import MutationRequest
from piano_app.domain.score.document.services.mutation.instructions.requests.delete import (
    DeleteRequest,
)
from piano_app.domain.score.document.services.pitch.score_pitch import ScorePitch

from .base import PitchPostprocessor


class PitchRelationsPostprocessor(PitchPostprocessor):
    """What a gesture may leave behind about pitch, judged once it is over: a tie whose notes
    no longer sound the same is deleted. A chord holding one pitch twice is refused later, by
    ``ChordUnisonGuard``."""

    def search_fixes(
        self,
        *,
        document: ScoreDocument,
        geometry: ScoreGeometry,
        pitch: ScorePitch,
    ) -> Sequence[MutationRequest]:
        ties: list[Tie] = []
        for voice in document.voices:
            for leaf in iter_leaves(voice):
                carriers: list[Carrier | None] = [leaf.carrier]
                for group in (leaf.grace_before, leaf.grace_after):
                    if group is not None:
                        carriers.extend(item.carrier for item in group.grace_items)

                for carrier in carriers:
                    if not isinstance(carrier, NoteCarrier):
                        continue

                    for note in carrier.notes:
                        for relation in note.relations:
                            if isinstance(relation, Tie) and not any(
                                relation is other for other in ties
                            ):
                                ties.append(relation)

        fixes: list[MutationRequest] = []
        for tie in ties:
            if pitch.pitch_of(note=tie.start).midi_note != pitch.pitch_of(note=tie.end).midi_note:
                fixes.append(DeleteRequest(target=tie))

        return fixes
