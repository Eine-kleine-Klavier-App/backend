from fractions import Fraction

import pytest
from tests.unit.domain.document_builders import note, score

from piano_app.domain.score.document.models.material import Note
from piano_app.domain.score.document.models.notation import Accidental
from piano_app.domain.score.document.models.relations import Tie
from piano_app.domain.score.document.services.geometry.score_geometry import ScoreGeometry
from piano_app.domain.score.document.services.mutation import build_compiler, build_engine
from piano_app.domain.score.document.services.mutation.compiler import (
    ShiftStaffStepsIntent,
    ShiftUnit,
)
from piano_app.domain.score.document.services.mutation.instructions import MutationRejectedError


@pytest.mark.parametrize("delta", [-1, 1])
@pytest.mark.parametrize("reverse", [False, True])
def test_group_shift_is_relative_atomic_and_keeps_accidentals_positions_and_identity(
    delta, reverse
):
    document = score()
    first = note(document, Fraction(0), step=-2)
    second = Note.create(
        note_carrier=first.note_carrier,
        staff=first.staff,
        staff_step=-1,
        accidental=Accidental.NATURAL,
    )
    third = note(document, Fraction(1, 4), staff=1, voice=1, step=3)
    third.set_accidental(accidental=Accidental.FLAT)
    engine = build_engine()
    engine.process(document=document, requests=[])
    geometry = ScoreGeometry(document=document)
    selected = [first, second, third]
    before = [
        (n.id, n.staff, n.staff_step, n.accidental, n.note_carrier, n.note_carrier.owner)
        for n in selected
    ]
    spans = [geometry.global_span_of(container=n.note_carrier.owner) for n in selected]
    ids = [n.id for n in selected]
    if reverse:
        ids.reverse()
    requests = build_compiler().compile(
        document=document,
        intent=ShiftStaffStepsIntent(
            note_ids=tuple(ids + ids), delta=delta, unit=ShiftUnit.STAFF_STEP
        ),
    )
    assert len(requests) == 3
    log = engine.process(document=document, requests=requests)
    assert [n.staff_step for n in selected] == [-2 + delta, -1 + delta, 3 + delta]
    assert [
        (n.id, n.staff, n.accidental, n.note_carrier, n.note_carrier.owner) for n in selected
    ] == [
        (id, staff, accidental, carrier, owner)
        for id, staff, step, accidental, carrier, owner in before
    ]
    assert [
        ScoreGeometry(document=document).global_span_of(container=n.note_carrier.owner)
        for n in selected
    ] == spans
    log.rollback()
    assert [n.staff_step for n in selected] == [-2, -1, 3]
    log.reapply()
    assert [n.staff_step for n in selected] == [-2 + delta, -1 + delta, 3 + delta]


@pytest.mark.parametrize("both", [False, True])
def test_tie_chain_moves_once_and_rolls_back_together(both):
    document = score()
    a = note(document, Fraction(0))
    b = note(document, Fraction(1, 4))
    tie = Tie.create(start_note=a, end_note=b)
    engine = build_engine()
    engine.process(document=document, requests=[])
    requests = build_compiler().compile(
        document=document,
        intent=ShiftStaffStepsIntent(
            note_ids=(a.id, b.id) if both else (a.id,), delta=1, unit=ShiftUnit.STAFF_STEP
        ),
    )
    log = engine.process(document=document, requests=requests)
    assert (a.staff_step, b.staff_step) == (-1, -1)
    assert tie.start is a and tie.end is b
    log.rollback()
    assert (a.staff_step, b.staff_step) == (-2, -2)


def test_collision_rolls_back_every_selected_note():
    document = score()
    a = note(document, Fraction(0), step=-2)
    Note.create(
        note_carrier=a.note_carrier, staff=a.staff, staff_step=-1, accidental=Accidental.NATURAL
    )
    b = note(document, Fraction(1, 4), step=4)
    engine = build_engine()
    engine.process(document=document, requests=[])
    requests = build_compiler().compile(
        document=document,
        intent=ShiftStaffStepsIntent(note_ids=(b.id, a.id), delta=1, unit=ShiftUnit.STAFF_STEP),
    )
    with pytest.raises(MutationRejectedError):
        engine.process(document=document, requests=requests)
    assert (a.staff_step, b.staff_step) == (-2, 4)


@pytest.mark.parametrize("bad", ["empty", "missing", "carrier", "zero", "large"])
def test_bad_selection_or_delta_is_rejected_before_mutation(bad):
    document = score()
    a = note(document, Fraction(0))
    ids = (
        ()
        if bad == "empty"
        else (a.id, "missing")
        if bad == "missing"
        else (a.note_carrier.id,)
        if bad == "carrier"
        else (a.id,)
    )
    delta = 0 if bad == "zero" else 2 if bad == "large" else 1
    with pytest.raises(MutationRejectedError):
        build_compiler().compile(
            document=document,
            intent=ShiftStaffStepsIntent(note_ids=ids, delta=delta, unit=ShiftUnit.STAFF_STEP),
        )
    assert a.staff_step == -2


@pytest.mark.parametrize("delta", [-1, 1])
@pytest.mark.parametrize("duplicate_id", [False, True])
def test_single_note_skips_one_unison_and_history_preserves_the_chord(delta, duplicate_id):
    document = score()
    moving = note(document, Fraction(0), step=-2)
    stationary = Note.create(
        note_carrier=moving.note_carrier,
        staff=moving.staff,
        staff_step=-2 + delta,
        accidental=Accidental.NATURAL,
    )
    engine = build_engine()
    engine.process(document=document, requests=[])
    requests = build_compiler().compile(
        document=document,
        intent=ShiftStaffStepsIntent(
            note_ids=(moving.id, moving.id) if duplicate_id else (moving.id,),
            delta=delta,
            unit=ShiftUnit.STAFF_STEP,
        ),
    )
    assert moving.staff_step == -2
    log = engine.process(document=document, requests=requests)
    assert moving.staff_step == -2 + 2 * delta
    assert stationary.staff_step == -2 + delta
    assert moving.accidental is Accidental.NATURAL
    log.rollback()
    assert moving.staff_step == -2
    log.reapply()
    assert moving.staff_step == -2 + 2 * delta


@pytest.mark.parametrize("delta", [-1, 1])
def test_every_occupied_staff_step_is_skipped(delta):
    document = score()
    moving = note(document, Fraction(0), step=-2)
    for distance in (1, 2):
        Note.create(
            note_carrier=moving.note_carrier,
            staff=moving.staff,
            staff_step=-2 + distance * delta,
            accidental=Accidental.NATURAL,
        )
    engine = build_engine()
    engine.process(document=document, requests=[])
    engine.process(
        document=document,
        requests=build_compiler().compile(
            document=document,
            intent=ShiftStaffStepsIntent(
                note_ids=(moving.id,), delta=delta, unit=ShiftUnit.STAFF_STEP
            ),
        ),
    )
    assert moving.staff_step == -2 + 3 * delta
    assert moving.accidental is Accidental.NATURAL


@pytest.mark.parametrize(
    "other_accidental, expected", [(Accidental.NATURAL, -1), (Accidental.SHARP, 0)]
)
def test_skip_uses_sounding_pitch_instead_of_staff_step(other_accidental, expected):
    document = score()
    moving = note(document, Fraction(0), step=-2)
    moving.set_accidental(accidental=Accidental.SHARP)
    Note.create(
        note_carrier=moving.note_carrier,
        staff=moving.staff,
        staff_step=-1,
        accidental=other_accidental,
    )
    engine = build_engine()
    engine.process(document=document, requests=[])
    log = engine.process(
        document=document,
        requests=build_compiler().compile(
            document=document,
            intent=ShiftStaffStepsIntent(note_ids=(moving.id,), delta=1, unit=ShiftUnit.STAFF_STEP),
        ),
    )
    assert moving.staff_step == expected
    assert moving.accidental is Accidental.SHARP
    log.rollback()
    assert moving.staff_step == -2


def test_enharmonic_collision_on_different_staff_step_is_skipped():
    document = score()
    moving = note(document, Fraction(0), step=-2)
    moving.set_accidental(accidental=Accidental.SHARP)
    Note.create(
        note_carrier=moving.note_carrier,
        staff=moving.staff,
        staff_step=0,
        accidental=Accidental.FLAT,
    )
    engine = build_engine()
    engine.process(document=document, requests=[])
    engine.process(
        document=document,
        requests=build_compiler().compile(
            document=document,
            intent=ShiftStaffStepsIntent(note_ids=(moving.id,), delta=1, unit=ShiftUnit.STAFF_STEP),
        ),
    )
    assert moving.staff_step == 0
    assert moving.accidental is Accidental.SHARP


def test_skip_propagates_along_tie_and_undo_restores_both():
    document = score()
    moving = note(document, Fraction(0), step=-2)
    tied = note(document, Fraction(1, 4), step=-2)
    tie = Tie.create(start_note=moving, end_note=tied)
    Note.create(
        note_carrier=moving.note_carrier,
        staff=moving.staff,
        staff_step=-1,
        accidental=Accidental.NATURAL,
    )
    engine = build_engine()
    engine.process(document=document, requests=[])
    log = engine.process(
        document=document,
        requests=build_compiler().compile(
            document=document,
            intent=ShiftStaffStepsIntent(note_ids=(moving.id,), delta=1, unit=ShiftUnit.STAFF_STEP),
        ),
    )
    assert (moving.staff_step, tied.staff_step) == (0, 0)
    assert tie.start is moving and tie.end is tied
    log.rollback()
    assert (moving.staff_step, tied.staff_step) == (-2, -2)


def test_unison_on_other_staff_of_same_chord_is_skipped():
    document = score()
    moving = note(document, Fraction(0), step=-2)
    Note.create(
        note_carrier=moving.note_carrier,
        staff=document.staffs[1],
        staff_step=11,
        accidental=Accidental.NATURAL,
    )
    engine = build_engine()
    engine.process(document=document, requests=[])
    engine.process(
        document=document,
        requests=build_compiler().compile(
            document=document,
            intent=ShiftStaffStepsIntent(note_ids=(moving.id,), delta=1, unit=ShiftUnit.STAFF_STEP),
        ),
    )
    assert moving.staff_step == 0


def test_collision_on_tied_chord_still_rejects_and_restores_the_entire_gesture():
    document = score()
    moving = note(document, Fraction(0), step=-2)
    tied = note(document, Fraction(1, 4), step=-2)
    Tie.create(start_note=moving, end_note=tied)
    for carrier, step in [(moving.note_carrier, -1), (tied.note_carrier, 0)]:
        Note.create(
            note_carrier=carrier,
            staff=moving.staff,
            staff_step=step,
            accidental=Accidental.NATURAL,
        )
    engine = build_engine()
    engine.process(document=document, requests=[])
    requests = build_compiler().compile(
        document=document,
        intent=ShiftStaffStepsIntent(note_ids=(moving.id,), delta=1, unit=ShiftUnit.STAFF_STEP),
    )
    with pytest.raises(MutationRejectedError):
        engine.process(document=document, requests=requests)
    assert (moving.staff_step, tied.staff_step) == (-2, -2)


def _chord(document, *written):
    first_step, first_accidental = written[0]
    first = note(document, Fraction(0), step=first_step)
    first.set_accidental(accidental=first_accidental)
    return [first] + [
        Note.create(
            note_carrier=first.note_carrier,
            staff=first.staff,
            staff_step=step,
            accidental=accidental,
        )
        for step, accidental in written[1:]
    ]


def _shift(document, notes, delta):
    engine = build_engine()
    return engine.process(
        document=document,
        requests=build_compiler().compile(
            document=document,
            intent=ShiftStaffStepsIntent(note_ids=tuple(n.id for n in notes), delta=delta),
        ),
    )


def _written(notes):
    return [(n.staff_step, n.accidental) for n in notes]


N, S, F = Accidental.NATURAL, Accidental.SHARP, Accidental.FLAT


@pytest.mark.parametrize(
    "before, delta, after",
    [
        ((3, S), 1, (4, N)),  # A#4 -> B4
        ((3, N), 1, (3, S)),  # A4 -> A#4
        ((4, N), -1, (4, F)),  # B4 -> Bb4
        ((0, N), 1, (1, N)),  # E4 -> F4, not E#4
        ((1, N), -1, (0, N)),  # F4 -> E4
        ((5, N), -1, (4, N)),  # C5 -> B4, not Cb5
    ],
)
def test_a_semitone_is_spelled_by_its_direction(before, delta, after):
    document = score()
    (moving,) = _chord(document, before)
    build_engine().process(document=document, requests=[])
    log = _shift(document, [moving], delta)
    assert _written([moving]) == [after]
    log.rollback()
    assert _written([moving]) == [before]


@pytest.mark.parametrize(
    "moving, others, delta, after",
    [
        ((3, S), [(5, N)], 1, (4, N)),  # A#4 under C5 -> B4
        ((4, N), [(5, N), (5, S)], 1, (6, N)),  # B4 over C5, C#5 -> D5
        ((3, N), [(4, F), (4, N), (5, N)], 1, (5, S)),  # A4 through Bb4, B4, C5 -> C#5
        ((6, N), [(6, F), (5, N), (4, N)], -1, (4, F)),  # D5 through Db5, C5, B4 -> Bb4
    ],
)
def test_a_note_selected_alone_passes_every_occupied_semitone(moving, others, delta, after):
    document = score()
    notes = _chord(document, moving, *others)
    build_engine().process(document=document, requests=[])
    log = _shift(document, notes[:1], delta)
    assert _written(notes) == [after, *others]
    log.rollback()
    assert _written(notes) == [moving, *others]


def test_a_second_semitone_up_passes_the_note_above():
    document = score()
    moving, other = _chord(document, (3, S), (5, N))
    build_engine().process(document=document, requests=[])
    _shift(document, [moving], 1)
    assert _written([moving, other]) == [(4, N), (5, N)]
    _shift(document, [moving], 1)
    assert _written([moving, other]) == [(5, S), (5, N)]


def test_notes_selected_together_keep_the_common_semitone():
    document = score()
    low, high = _chord(document, (-2, N), (0, N))  # C4, E4
    build_engine().process(document=document, requests=[])
    _shift(document, [low, high], 1)
    assert _written([low, high]) == [(-2, S), (1, N)]


def test_notes_selected_together_do_not_pass_an_unselected_note():
    document = score()
    notes = _chord(document, (-2, N), (0, N), (1, N))  # C4, E4, F4
    build_engine().process(document=document, requests=[])
    with pytest.raises(MutationRejectedError):
        _shift(document, notes[:2], 1)
    assert _written(notes) == [(-2, N), (0, N), (1, N)]


def test_a_semitone_carries_its_accidental_along_a_tie():
    document = score()
    a = note(document, Fraction(0), step=-2)
    b = note(document, Fraction(1, 4), step=-2)
    Tie.create(start_note=a, end_note=b)
    build_engine().process(document=document, requests=[])
    _shift(document, [a], 1)
    assert _written([a, b]) == [(-2, S), (-2, S)]


def test_a_semitone_passes_a_pitch_held_on_the_other_staff():
    document = score()
    moving = note(document, Fraction(0), step=-2)
    other = Note.create(
        note_carrier=moving.note_carrier,
        staff=document.staffs[1],
        staff_step=10,
        accidental=Accidental.SHARP,
    )
    build_engine().process(document=document, requests=[])
    _shift(document, [moving], 1)
    assert _written([moving, other]) == [(-1, N), (10, S)]
