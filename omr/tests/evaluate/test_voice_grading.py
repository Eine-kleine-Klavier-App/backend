"""The grade of the voices: the weight of a line broken over the barline, the wrong notes and the
broken links."""

import pytest

from omr.evaluate.voice_grading import Continuity, GradedNote, broken_lines, kept_links, wrong_notes


def _note(*, measure: int, voice: str, line: int, pitch: float, staff: int = 0) -> GradedNote:
    return GradedNote(
        piece="piece",
        measure=measure,
        staff=staff,
        up=True,
        truth=voice,
        read=line,
        line=line,
        pitch=pitch,
        order=(0, measure),
    )


def test_the_next_measure_alike_weighs_fully() -> None:
    assert Continuity().weight(silence=1, before=72, after=70, same_staff=True) == 1.0


def test_a_long_silence_weighs_less_and_a_larger_nearness_more() -> None:
    assert Continuity().weight(silence=4, before=72, after=72, same_staff=True) == 0.25
    assert Continuity(nearness=2).weight(silence=4, before=72, after=72, same_staff=True) == 0.5


def test_a_voice_back_an_octave_away_weighs_nothing_unless_the_limit_is_wider() -> None:
    assert Continuity().weight(silence=1, before=72, after=60, same_staff=True) == 0.0
    assert Continuity(unlike=24).weight(
        silence=1, before=72, after=60, same_staff=True
    ) == pytest.approx(12 / 19)


def test_another_staff_weighs_by_its_share() -> None:
    assert Continuity().weight(silence=1, before=60, after=60, same_staff=False) == 0.5


def test_a_voice_begun_afresh_at_the_next_barline_is_one_whole_break() -> None:
    # as Bellheart, measure 9: the file's voice goes on, the model begins line 2
    notes: list[GradedNote] = [
        _note(measure=8, voice="5", line=1, pitch=66),
        _note(measure=8, voice="5", line=1, pitch=68),
        _note(measure=9, voice="5", line=2, pitch=64),
        _note(measure=9, voice="5", line=2, pitch=63),
    ]
    broken, total, errors = broken_lines(notes=notes, continuity=Continuity())
    assert (broken, total) == (1.0, 1.0)
    assert errors[0][2:] == (9, "5")


def test_a_voice_kept_in_its_line_breaks_nothing() -> None:
    notes: list[GradedNote] = [
        _note(measure=1, voice="a", line=1, pitch=76),
        _note(measure=2, voice="a", line=1, pitch=74),
    ]
    assert broken_lines(notes=notes, continuity=Continuity())[:2] == (0.0, 1.0)


def test_a_note_seated_with_the_other_voice_is_one_wrong_note() -> None:
    notes: list[GradedNote] = [
        *(
            GradedNote(piece=0, measure=1, staff=0, up=True, truth="a", read=1, line=1)
            for _ in range(3)
        ),
        GradedNote(piece=0, measure=1, staff=0, up=False, truth="b", read=2, line=2),
        GradedNote(piece=0, measure=1, staff=0, up=False, truth="b", read=1, line=1),
    ]
    found: dict[str, tuple[int, int]] = wrong_notes(notes=notes)
    assert found["all notes"] == (1, 5)
    assert found["staves of 2 voices"] == (1, 5)
    assert found["notes off their voice's home staff"] == (0, 0)


def test_a_line_that_swaps_voices_over_the_barline_is_wrong_over_the_piece() -> None:
    # by measure each grouping is right; over the piece line 1 is "a" then "b"
    notes: list[GradedNote] = [
        GradedNote(piece=0, measure=1, staff=0, up=True, truth="a", read=1, line=1),
        GradedNote(piece=0, measure=1, staff=0, up=True, truth="a", read=1, line=1),
        GradedNote(piece=0, measure=1, staff=0, up=False, truth="b", read=2, line=2),
        GradedNote(piece=0, measure=2, staff=0, up=False, truth="b", read=1, line=1),
        GradedNote(piece=0, measure=2, staff=0, up=True, truth="a", read=2, line=2),
    ]
    assert wrong_notes(notes=notes)["all notes"] == (0, 5)
    assert wrong_notes(notes=notes, whole_piece=True)["all notes"] == (2, 5)


def test_a_swap_of_two_lines_breaks_one_link_of_each() -> None:
    # two voices over three measures; the lines swap at the second barline and stay swapped
    def note(*, measure: int, truth: str, line: str) -> GradedNote:
        return GradedNote(
            piece="piece",
            measure=measure,
            staff=0,
            up=True,
            truth=truth,
            read=line,
            line=line,
            order=(0, measure),
            strand=0 if truth == "a" else 1,
        )

    notes: list[GradedNote] = [
        note(measure=0, truth="a", line="1"),
        note(measure=0, truth="b", line="2"),
        note(measure=1, truth="a", line="2"),
        note(measure=1, truth="b", line="1"),
        note(measure=2, truth="a", line="2"),
        note(measure=2, truth="b", line="1"),
    ]
    links, _ = kept_links(notes=notes, continuity=Continuity())
    assert links["all links"] == (2, 4)
    assert links["over the barline"] == (2, 4)
