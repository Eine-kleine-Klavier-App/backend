"""The PDF reader against a stand-in for the recognition service, so no service is needed."""

import httpx
import pytest

from piano_app.adapters.outbound.importers.pdf.reader import PdfReader
from piano_app.application.errors import ImportFormatUnsupportedError
from piano_app.application.ports.importing import (
    ImportRefusedError,
    ImportUnavailableError,
    IssueKind,
    SourceScore,
)

_SCORE = """{"title": null, "staff_count": 2, "measures": [{"number": "1", "index": 0,
"time": {"beats": 4, "beat_type": 4}, "is_implicit": false, "extent": "4", "notes": [],
"clefs": [], "keys": [{"onset": "0", "fifths": -2}], "dynamics": [], "wedges": [], "tempos": [],
"pedals": [], "octave_shifts": [], "slurs": [], "barlines": []}],
"issues": [{"kind": "changed", "measure": "1", "message": "Check this measure.", "onset": null}]}"""


def _reader(*, status: int = 200, body: str = _SCORE) -> PdfReader:
    def answer(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/recognize"
        assert request.content == b"%PDF-"
        return httpx.Response(status_code=status, text=body)

    return PdfReader(
        client=httpx.AsyncClient(
            base_url="http://recognition", transport=httpx.MockTransport(answer)
        )
    )


def _unreachable(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("Connection refused.", request=request)


def test_a_file_is_taken_by_its_extension() -> None:
    reader: PdfReader = _reader()

    reader.check_compatibility(filename="Score.PDF")
    with pytest.raises(ImportFormatUnsupportedError):
        reader.check_compatibility(filename="score.musicxml")


async def test_a_file_of_another_format_is_refused_before_it_is_read() -> None:
    with pytest.raises(ImportFormatUnsupportedError):
        await _reader().read(data=b"%PDF-", filename="score.musicxml")


async def test_a_pdf_without_its_first_bytes_is_refused() -> None:
    with pytest.raises(ImportRefusedError) as refused:
        await _reader().read(data=b"<?xml", filename="score.pdf")

    assert refused.value.reason == "The file is not a PDF."


async def test_the_score_the_service_answers_is_read() -> None:
    score: SourceScore = await _reader().read(data=b"%PDF-", filename="score.pdf")

    assert score.measures[0].keys[0].fifths == -2
    assert score.measures[0].extent == 4
    assert score.issues[0].kind is IssueKind.CHANGED


async def test_a_pdf_the_service_refuses_is_refused_with_its_reason() -> None:
    reader: PdfReader = _reader(status=422, body='{"refused": "No music."}')

    with pytest.raises(ImportRefusedError) as refused:
        await reader.read(data=b"%PDF-", filename="score.pdf")

    assert refused.value.reason == "No music."


async def test_a_busy_or_unreachable_service_leaves_the_file_for_later() -> None:
    unreachable: PdfReader = PdfReader(
        client=httpx.AsyncClient(
            base_url="http://recognition", transport=httpx.MockTransport(_unreachable)
        )
    )

    for reader in (_reader(status=503, body=""), unreachable):
        with pytest.raises(ImportUnavailableError):
            await reader.read(data=b"%PDF-", filename="score.pdf")


@pytest.mark.parametrize(("status", "body"), [(500, ""), (200, '{"title": 1}')])
async def test_an_answer_outside_the_contract_is_not_given_to_the_user(
    status: int, body: str
) -> None:
    with pytest.raises(Exception) as raised:
        await _reader(status=status, body=body).read(data=b"%PDF-", filename="score.pdf")

    assert not isinstance(raised.value, (ImportRefusedError, ImportUnavailableError))
