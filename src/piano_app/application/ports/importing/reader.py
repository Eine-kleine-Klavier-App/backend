from typing import Protocol

from piano_app.application.contracts.importing import SourceScore


class ScoreFormatReader(Protocol):
    """Reads files of the formats it takes into the source score."""

    def check_compatibility(self, *, filename: str) -> None:
        """Raises ``ImportFormatUnsupportedError`` when the file's extension is not one it takes.
        Only the name is looked at, so the answer comes at once."""
        ...

    async def read(self, *, data: bytes, filename: str) -> SourceScore:
        """Raises ``ImportFormatUnsupportedError`` as ``check_compatibility`` does,
        ``ImportRefusedError`` when the file cannot be imported at all and
        ``ImportUnavailableError`` when it cannot be read now but may be later."""
        ...
