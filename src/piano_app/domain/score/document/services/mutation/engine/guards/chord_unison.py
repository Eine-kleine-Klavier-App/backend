from collections.abc import Sequence

from piano_app.domain.score.document.models import ScoreDocument
from piano_app.domain.score.document.models.material import Carrier, NoteCarrier
from piano_app.domain.score.document.services.geometry.score_geometry import ScoreGeometry
from piano_app.domain.score.document.services.helpers import iter_leaves
from piano_app.domain.score.document.services.mutation.instructions import (
    MutationRejectedError,
    MutationRequest,
)
from piano_app.domain.score.document.services.pitch.score_pitch import ScorePitch

from .base import PitchGuard


class ChordUnisonGuard(PitchGuard):
    """Reject a settled mutation that leaves a chord holding two noteheads of one sounding
    pitch, a grace chord included. Notes of different voices are different carriers and may
    sound in unison. A note whose pitch cannot be resolved — no clef in force — is a broken
    state and raises ``PitchResolutionError``."""

    def search_fixes(
        self,
        *,
        document: ScoreDocument,
        geometry: ScoreGeometry,
        pitch: ScorePitch,
    ) -> Sequence[MutationRequest]:
        for voice in document.voices:
            for leaf in iter_leaves(voice):
                carriers: list[Carrier | None] = [leaf.carrier]
                for group in (leaf.grace_before, leaf.grace_after):
                    if group is not None:
                        carriers.extend(item.carrier for item in group.grace_items)

                for carrier in carriers:
                    if not isinstance(carrier, NoteCarrier):
                        continue

                    sounding: set[int] = set()
                    for note in carrier.notes:
                        midi_note: int = pitch.pitch_of(note=note).midi_note
                        if midi_note in sounding:
                            raise MutationRejectedError("A chord cannot hold one pitch twice.")

                        sounding.add(midi_note)

        return ()
