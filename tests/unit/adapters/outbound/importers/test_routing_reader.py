import pytest

from piano_app.adapters.outbound.importers.routing import RoutingScoreReader
from piano_app.application.errors import ImportFormatUnsupportedError
from piano_app.application.ports.importing import SourceScore


class _Reader:
    def __init__(self, *, extensions: frozenset[str], title: str) -> None:
        self._extensions: frozenset[str] = extensions
        self._title: str = title

    @property
    def extensions(self) -> frozenset[str]:
        return self._extensions

    def check_compatibility(self, *, filename: str) -> None:
        return None

    async def read(self, *, data: bytes, filename: str) -> SourceScore:
        return SourceScore(title=self._title, staff_count=2, measures=(), issues=())


def _routing() -> RoutingScoreReader:
    reader: RoutingScoreReader = RoutingScoreReader()
    reader.register(reader=_Reader(extensions=frozenset({"musicxml", "xml"}), title="xml"))
    reader.register(reader=_Reader(extensions=frozenset({"pdf"}), title="pdf"))
    return reader


async def test_a_file_is_read_by_the_reader_registered_for_its_extension() -> None:
    reader: RoutingScoreReader = _routing()

    assert (await reader.read(data=b"", filename="Etude.PDF")).title == "pdf"
    assert (await reader.read(data=b"", filename="etude.xml")).title == "xml"


async def test_a_file_no_reader_takes_is_refused_before_it_is_read() -> None:
    reader: RoutingScoreReader = _routing()

    with pytest.raises(ImportFormatUnsupportedError):
        reader.check_compatibility(filename="etude.docx")

    with pytest.raises(ImportFormatUnsupportedError):
        await reader.read(data=b"", filename="etude")


def test_two_readers_of_one_extension_are_refused_when_registered() -> None:
    reader: RoutingScoreReader = _routing()

    with pytest.raises(ValueError, match=r"\.xml"):
        reader.register(reader=_Reader(extensions=frozenset({"mxl", "xml"}), title="other"))

    with pytest.raises(ImportFormatUnsupportedError):
        reader.check_compatibility(filename="etude.mxl")
