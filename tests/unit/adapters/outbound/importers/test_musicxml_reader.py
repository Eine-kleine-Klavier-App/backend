import asyncio
from fractions import Fraction
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from piano_app.adapters.outbound.importers.musicxml import archive
from piano_app.adapters.outbound.importers.musicxml.reader import MusicXmlReader
from piano_app.application.errors import ImportFormatUnsupportedError
from piano_app.application.ports.importing import (
    ImportIssue,
    ImportRefusedError,
    IssueKind,
    SourceNote,
    SourceScore,
)

_ATTRIBUTES: str = """
  <attributes>
    <divisions>2</divisions>
    <key><fifths>1</fifths></key>
    <time><beats>3</beats><beat-type>4</beat-type></time>
    <staves>2</staves>
    <clef number="1"><sign>G</sign><line>2</line></clef>
    <clef number="2"><sign>F</sign><line>4</line></clef>
  </attributes>"""


def _score(*, measures: str, part_count: int = 1, header: str = "") -> bytes:
    parts: str = "".join(
        f'<part id="P{number}">{measures}</part>' for number in range(1, part_count + 1)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 3.1 Partwise//EN" '
        '"http://www.musicxml.org/dtds/partwise.dtd">'
        f"<score-partwise><work><work-title>Etude</work-title></work>{header}{parts}</score-partwise>"
    ).encode()


def _read(*, measures: str, **keywords: object) -> SourceScore:
    return asyncio.run(
        MusicXmlReader().read(data=_score(measures=measures, **keywords), filename="score.musicxml")
    )  # type: ignore[arg-type]


def _issues(score: SourceScore, kind: IssueKind) -> list[ImportIssue]:
    return [issue for issue in score.issues if issue.kind is kind]


_FIRST_MEASURE: str = f"""
<measure number="1">{_ATTRIBUTES}
  <note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice>
    <type>quarter</type><staff>1</staff></note>
  <note><pitch><step>E</step><alter>-1</alter><octave>5</octave></pitch><duration>2</duration>
    <voice>1</voice><type>quarter</type><staff>1</staff><tie type="start"/></note>
  <note><chord/><pitch><step>G</step><octave>5</octave></pitch><duration>2</duration>
    <voice>1</voice><type>quarter</type><staff>1</staff></note>
  <note><rest/><duration>2</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>
  <backup><duration>6</duration></backup>
  <note><pitch><step>C</step><octave>3</octave></pitch><duration>6</duration><voice>2</voice>
    <type>half</type><dot/><staff>2</staff></note>
</measure>"""


def test_a_measure_is_read_as_written_with_onsets_in_quarter_notes() -> None:
    score: SourceScore = _read(measures=_FIRST_MEASURE)

    (measure,) = score.measures
    assert score.title == "Etude"
    assert score.staff_count == 2
    assert (measure.time.beats, measure.time.beat_type) == (3, 4)
    assert measure.keys[0].fifths == 1
    assert [(clef.staff, clef.sign, clef.line) for clef in measure.clefs] == [
        (1, "G", 2),
        (2, "F", 4),
    ]
    assert measure.extent == Fraction(3)

    upper: list[SourceNote] = [note for note in measure.notes if note.voice == 1]
    assert [(note.onset, note.duration) for note in upper] == [
        (Fraction(0), Fraction(1)),
        (Fraction(1), Fraction(1)),
        (Fraction(1), Fraction(1)),
        (Fraction(2), Fraction(1)),
    ]
    flat: SourceNote = upper[1]
    assert flat.pitch is not None and (flat.pitch.step, flat.pitch.alter) == ("E", -1)
    assert flat.tie_start and not flat.tie_stop
    assert upper[2].is_chord_member
    assert upper[3].pitch is None

    lower: SourceNote = next(note for note in measure.notes if note.voice == 2)
    assert (lower.onset, lower.duration, lower.staff, lower.dots) == (
        Fraction(0),
        Fraction(3),
        2,
        1,
    )
    assert lower.written_type == "half"


def test_a_file_with_a_doctype_is_read() -> None:
    score: SourceScore = _read(measures=_FIRST_MEASURE)

    assert len(score.measures) == 1


def test_the_time_signature_in_force_follows_into_later_measures() -> None:
    second: str = """<measure number="2" implicit="yes">
      <note><rest measure="yes"/><duration>2</duration></note></measure>"""

    score: SourceScore = _read(measures=_FIRST_MEASURE + second)

    assert [(m.number, m.time.beats, m.is_implicit) for m in score.measures] == [
        ("1", 3, False),
        ("2", 3, True),
    ]
    assert score.measures[1].notes[0].is_measure_rest


def test_a_tuplet_and_a_grace_note_are_read() -> None:
    measures: str = f"""<measure number="1">{_ATTRIBUTES}
      <note><grace/><pitch><step>D</step><octave>5</octave></pitch><type>eighth</type></note>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>1</duration>
        <type>eighth</type><time-modification><actual-notes>3</actual-notes>
        <normal-notes>2</normal-notes></time-modification></note></measure>"""

    grace, triplet = _read(measures=measures).measures[0].notes

    assert grace.is_grace and grace.duration == 0 and grace.onset == 0
    assert triplet.tuplet == (3, 2)


def test_what_the_score_has_no_place_for_is_reported_with_its_measure() -> None:
    measures: str = f"""<measure number="7">{_ATTRIBUTES}
      <direction><direction-type><words>dolce</words></direction-type></direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration>
        <type>quarter</type><lyric><text>la</text></lyric></note></measure>"""

    skipped: list[ImportIssue] = _issues(_read(measures=measures), IssueKind.SKIPPED)

    assert [(issue.measure, issue.message) for issue in skipped] == [
        ("7", "<words> is not imported."),
        ("7", "<lyric> is not imported."),
    ]


def test_what_is_left_out_is_reported_at_its_beat_and_a_break_at_none() -> None:
    measures: str = f"""<measure number="1">{_ATTRIBUTES}
      <print new-system="yes"/>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration>
        <type>quarter</type></note>
      <direction><direction-type><words>cresc.</words></direction-type></direction>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>2</duration>
        <type>quarter</type><lyric><text>la</text></lyric></note></measure>"""

    skipped: list[ImportIssue] = _issues(_read(measures=measures), IssueKind.SKIPPED)

    assert [(issue.message, issue.onset) for issue in skipped] == [
        ("<print> is not imported.", None),
        ("<words> is not imported.", Fraction(1)),
        ("<lyric> is not imported.", Fraction(1)),
    ]


def test_the_first_beam_and_the_stem_of_a_note_are_read() -> None:
    measures: str = f"""<measure number="1">{_ATTRIBUTES}
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice>
        <type>eighth</type><stem>down</stem><staff>1</staff>
        <beam number="1">begin</beam><beam number="2">begin</beam></note>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice>
        <type>16th</type><stem>down</stem><staff>1</staff>
        <beam number="1">continue</beam><beam number="2">forward hook</beam></note>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice>
        <type>eighth</type><stem>none</stem><staff>1</staff><beam number="1">end</beam></note>
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>3</duration><voice>1</voice>
        <type>half</type><staff>1</staff></note></measure>"""

    notes = _read(measures=measures).measures[0].notes

    assert [(note.beam, note.stem) for note in notes] == [
        ("begin", "down"),
        ("continue", "down"),
        ("end", None),
        (None, None),
    ]


def test_a_dynamic_and_a_wedge_say_the_staff_they_are_put_on() -> None:
    measures: str = f"""<measure number="1">{_ATTRIBUTES}
      <direction><direction-type><dynamics><mf/></dynamics></direction-type></direction>
      <direction><direction-type><dynamics><p/></dynamics></direction-type><staff>2</staff></direction>
      <direction><direction-type><wedge type="crescendo"/></direction-type><staff>2</staff>
      </direction></measure>"""

    measure = _read(measures=measures).measures[0]

    assert [(dynamic.marking, dynamic.staff) for dynamic in measure.dynamics] == [
        ("mf", 1),
        ("p", 2),
    ]
    assert [(wedge.kind, wedge.staff) for wedge in measure.wedges] == [("crescendo", 2)]


def test_a_microtone_is_rounded_and_reported() -> None:
    measures: str = f"""<measure number="1">{_ATTRIBUTES}
      <note><pitch><step>C</step><alter>0.5</alter><octave>5</octave></pitch>
        <duration>2</duration><type>quarter</type></note></measure>"""

    score: SourceScore = _read(measures=measures)

    note: SourceNote = score.measures[0].notes[0]
    assert note.pitch is not None and note.pitch.alter == 0
    assert [issue.kind for issue in score.issues] == [IssueKind.CHANGED]


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b"not xml at all", "not readable"),
        (b"<score-timewise/>", "Timewise"),
        (b"<html/>", "not MusicXML"),
        (b"<score-partwise></score-partwise>", "no music"),
        (_score(measures=_FIRST_MEASURE, part_count=2), "several parts"),
        (
            _score(measures=_FIRST_MEASURE.replace("<staves>2</staves>", "<staves>3</staves>")),
            "more than two staves",
        ),
        (
            _score(
                measures="<measure number='1'><attributes><divisions>1</divisions>"
                "</attributes></measure>"
            ),
            "no time signature",
        ),
        (
            _score(measures=_FIRST_MEASURE.replace("<beats>3</beats>", "<beats>3+2</beats>")),
            "composite",
        ),
    ],
)
def test_a_file_that_cannot_be_imported_is_refused_with_a_reason(data: bytes, reason: str) -> None:
    with pytest.raises(ImportRefusedError, match=reason):
        asyncio.run(MusicXmlReader().read(data=data, filename="score.musicxml"))


def test_an_entity_bomb_is_refused() -> None:
    bomb: bytes = (
        b'<?xml version="1.0"?><!DOCTYPE score-partwise [<!ENTITY a "aaaaaaaaaa">'
        b'<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]><score-partwise>&b;</score-partwise>'
    )

    with pytest.raises(ImportRefusedError, match="not readable"):
        asyncio.run(MusicXmlReader().read(data=bomb, filename="score.musicxml"))


def _mxl(*, document: bytes, container: bytes | None = None) -> bytes:
    default: bytes = (
        b'<container><rootfiles><rootfile full-path="score.xml"/></rootfiles></container>'
    )
    buffer: BytesIO = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive_file:
        archive_file.writestr("META-INF/container.xml", container or default)
        archive_file.writestr("score.xml", document)

    return buffer.getvalue()


def test_a_compressed_file_is_read_through_its_container() -> None:
    data: bytes = _mxl(document=_score(measures=_FIRST_MEASURE))

    score: SourceScore = asyncio.run(MusicXmlReader().read(data=data, filename="score.mxl"))

    assert len(score.measures) == 1


def test_a_compressed_file_that_is_too_large_or_too_dense_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data: bytes = _mxl(document=_score(measures=_FIRST_MEASURE))

    monkeypatch.setattr(archive, "MAX_XML_BYTES", 100)
    with pytest.raises(ImportRefusedError, match="too large"):
        asyncio.run(MusicXmlReader().read(data=data, filename="score.mxl"))

    monkeypatch.undo()
    monkeypatch.setattr(archive, "MAX_COMPRESSION_RATIO", 1)
    with pytest.raises(ImportRefusedError, match="plausible"):
        asyncio.run(MusicXmlReader().read(data=data, filename="score.mxl"))

    monkeypatch.undo()
    with pytest.raises(ImportRefusedError, match=r"container\.xml"):
        asyncio.run(
            MusicXmlReader().read(
                data=_mxl(document=b"<a/>", container=b"<container>"), filename="score.mxl"
            )
        )


def test_a_file_is_taken_by_its_extension_in_any_case() -> None:
    reader: MusicXmlReader = MusicXmlReader()

    reader.check_compatibility(filename="Etude.MUSICXML")
    reader.check_compatibility(filename="etude.mxl")
    with pytest.raises(ImportFormatUnsupportedError):
        reader.check_compatibility(filename="etude.pdf")


def test_a_file_of_another_format_is_refused_before_it_is_read() -> None:
    with pytest.raises(ImportFormatUnsupportedError):
        asyncio.run(
            MusicXmlReader().read(data=_score(measures=_FIRST_MEASURE), filename="etude.pdf")
        )
