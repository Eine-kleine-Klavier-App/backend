"""Small MusicXML files for tests: notes and backups as text, and the measures read from a file."""

import tempfile
from collections.abc import Sequence
from pathlib import Path

from omr.dataset.score_voices import LabelFix, ScoreMeasure, read_score_measures


def note_xml(
    *,
    step: str,
    octave: int,
    duration: int,
    voice: int = 1,
    staff: int = 1,
    stem: str | None = "up",
    beam: str | None = None,
    tie: str | None = None,
    chord: bool = False,
    extra: str = "",
) -> str:
    """A note of a MusicXML measure whose divisions are 2 to the quarter (or as ``read_measures`` is
    given)."""
    return (
        "<note>"
        + ("<chord/>" if chord else "")
        + f"<pitch><step>{step}</step><octave>{octave}</octave></pitch>"
        + f"<duration>{duration}</duration>"
        + (f'<tie type="{tie}"/>' if tie else "")
        + f"<voice>{voice}</voice>"
        + (f"<stem>{stem}</stem>" if stem else "")
        + f"<staff>{staff}</staff>"
        + (f'<beam number="1">{beam}</beam>' if beam else "")
        + extra
        + "</note>"
    )


def backup_xml(*, duration: int) -> str:
    return f"<backup><duration>{duration}</duration></backup>"


def read_measures(
    *, parts: Sequence[Sequence[str]], divisions: int = 2, fixes: Sequence[LabelFix] = ()
) -> list[ScoreMeasure]:
    """The measures of a file of ``parts``, each a list of the contents of its measures in 4/4;
    one part holds two staves. The file is the piece ``piece``."""
    staves: str = "<staves>2</staves>" if len(parts) == 1 else ""
    body: str = ""
    for number, measures in enumerate(parts, start=1):
        body += f'<part id="P{number}">'
        for index, content in enumerate(measures, start=1):
            head: str = (
                f"<attributes><divisions>{divisions}</divisions>"
                f"<time><beats>4</beats><beat-type>4</beat-type></time>{staves}</attributes>"
                '<print><staff-layout number="2"><staff-distance>65</staff-distance>'
                "</staff-layout></print>"
                if index == 1
                else ""
            )
            body += f'<measure number="{index}">{head}{content}</measure>'
        body += "</part>"
    part_list: str = "".join(
        f'<score-part id="P{number}"><part-name>Piano</part-name></score-part>'
        for number in range(1, len(parts) + 1)
    )
    with tempfile.TemporaryDirectory() as folder:
        path: Path = Path(folder) / "piece" / "score.musicxml"
        path.parent.mkdir()
        path.write_text(
            f"<score-partwise><part-list>{part_list}</part-list>{body}</score-partwise>",
            encoding="utf-8",
        )
        return read_score_measures(path=path, fixes=fixes)
