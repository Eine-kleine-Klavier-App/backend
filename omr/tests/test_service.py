from fastapi.testclient import TestClient

from omr.service import build_service
from piano_app.application.contracts.importing import ImportRefusedError, SourceScore


def _recognize(*, data: bytes) -> SourceScore:
    if data != b"%PDF-":
        raise ImportRefusedError(reason="The PDF could not be opened.")
    return SourceScore(title="Etude", staff_count=2, measures=(), issues=())


def test_a_recognized_pdf_is_answered_with_its_source_score() -> None:
    with TestClient(build_service(recognize=_recognize)) as client:
        response = client.post("/recognize", content=b"%PDF-")

    assert response.status_code == 200
    assert response.json() == {"title": "Etude", "staff_count": 2, "measures": [], "issues": []}


def test_a_pdf_that_cannot_be_read_is_refused_with_the_reason() -> None:
    with TestClient(build_service(recognize=_recognize)) as client:
        response = client.post("/recognize", content=b"<?xml")

    assert response.status_code == 422
    assert response.json() == {"refused": "The PDF could not be opened."}
