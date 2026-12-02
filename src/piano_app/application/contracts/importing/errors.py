class ImportFormatUnsupportedError(Exception):
    """The uploaded file is not in a format the importer reads."""

    def __init__(self) -> None:
        super().__init__("This file format cannot be imported.")


class ImportRefusedError(Exception):
    """The file cannot be imported at all: no draft is made.

    ``reason`` is a message the user can read as it is (not a MusicXML file, too large, more
    than one part, ...).
    """

    def __init__(self, *, reason: str) -> None:
        super().__init__(reason)
        self.reason: str = reason


class ImportUnavailableError(Exception):
    """The file cannot be read now but may be later: what reads it is busy or down.

    ``reason`` is a message the user can read as it is.
    """

    def __init__(self, *, reason: str) -> None:
        super().__init__(reason)
        self.reason: str = reason
