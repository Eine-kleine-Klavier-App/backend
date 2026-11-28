from collections.abc import Sequence
from typing import Protocol

from piano_app.domain.score.document.models import ScoreDocument
from piano_app.domain.score.document.services.geometry.score_geometry import ScoreGeometry
from piano_app.domain.score.document.services.mutation.instructions import MutationRequest
from piano_app.domain.score.document.services.pitch.score_pitch import ScorePitch


class InvariantGuard(Protocol):
    """Guards are intended to keep invariants no analyzer has to remember: the engine asks
    them for fixes once, at the end of a pass after the postprocessors, against the live
    document.
    """

    def search_fixes(
        self,
        *,
        document: ScoreDocument,
        geometry: ScoreGeometry,
    ) -> Sequence[MutationRequest]: ...


class PitchGuard(Protocol):
    """A guard that also reads the transaction's pitch index: it judges what the notes sound
    like once the pass is over, after the guards that do not read it."""

    def search_fixes(
        self,
        *,
        document: ScoreDocument,
        geometry: ScoreGeometry,
        pitch: ScorePitch,
    ) -> Sequence[MutationRequest]: ...
