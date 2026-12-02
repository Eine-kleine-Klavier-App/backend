from typing import Protocol

from piano_app.application.contracts.importing import ImportFormatUnsupportedError, SourceScore
from piano_app.application.ports.importing import ScoreFormatReader

from .extensions import extension_of


class FormatReader(ScoreFormatReader, Protocol):
    """A reader of the formats whose extensions it names, lower case and without the dot.

    `RoutingScoreReader`'s own dependency contract.
    """

    @property
    def extensions(self) -> frozenset[str]: ...


class RoutingScoreReader:
    """Reads a file with the reader registered for its extension."""

    def __init__(self) -> None:
        self._readers_by_extension: dict[str, FormatReader] = {}

    def register(self, *, reader: FormatReader) -> None:
        """Raises ``ValueError`` when a reader already registered takes one of its extensions."""
        for extension in reader.extensions:
            if extension in self._readers_by_extension:
                raise ValueError(f"Two readers take .{extension} files.")

        for extension in reader.extensions:
            self._readers_by_extension[extension] = reader

    def check_compatibility(self, *, filename: str) -> None:
        self._reader_for(filename=filename)

    async def read(self, *, data: bytes, filename: str) -> SourceScore:
        reader: FormatReader = self._reader_for(filename=filename)

        return await reader.read(data=data, filename=filename)

    def _reader_for(self, *, filename: str) -> FormatReader:
        reader: FormatReader | None = self._readers_by_extension.get(
            extension_of(filename=filename)
        )
        if reader is None:
            raise ImportFormatUnsupportedError

        return reader
