import logging

import httpx
from pydantic import TypeAdapter

from piano_app.adapters.outbound.importers.extensions import extension_of
from piano_app.application.errors import ImportFormatUnsupportedError
from piano_app.application.ports.importing import (
    ImportRefusedError,
    ImportUnavailableError,
    SourceScore,
)

_LOG: logging.Logger = logging.getLogger(__name__)

_MAGIC: bytes = b"%PDF-"
_EXTENSIONS: frozenset[str] = frozenset({"pdf"})
_UNAVAILABLE: str = "PDF files cannot be recognized right now. Try again later."


class PdfReader:
    """Reads a PDF of piano music through the recognition service (``omr/src/omr/service.py``),
    which runs the networks apart from the app. ``client`` is bound to the service's address.

    An answer outside the service's contract is not a reason to give the user: it raises as it
    is, to be logged with its trace."""

    def __init__(self, *, client: httpx.AsyncClient) -> None:
        self._client: httpx.AsyncClient = client

    @property
    def extensions(self) -> frozenset[str]:
        return _EXTENSIONS

    def check_compatibility(self, *, filename: str) -> None:
        if extension_of(filename=filename) not in _EXTENSIONS:
            raise ImportFormatUnsupportedError

    async def read(self, *, data: bytes, filename: str) -> SourceScore:
        self.check_compatibility(filename=filename)
        if not data.startswith(_MAGIC):
            raise ImportRefusedError(reason="The file is not a PDF.")

        try:
            response: httpx.Response = await self._client.post(
                "/recognize", content=data, headers={"Content-Type": "application/pdf"}
            )
        except httpx.TransportError as error:
            _LOG.exception("The recognition service could not be reached.")
            raise ImportUnavailableError(reason=_UNAVAILABLE) from error

        if response.status_code == httpx.codes.UNPROCESSABLE_ENTITY:
            raise ImportRefusedError(reason=response.json()["refused"])
        if response.status_code == httpx.codes.SERVICE_UNAVAILABLE:
            raise ImportUnavailableError(reason=_UNAVAILABLE)
        response.raise_for_status()

        return TypeAdapter(SourceScore).validate_json(response.content)
