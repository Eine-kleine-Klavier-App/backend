from pathlib import PurePath


def extension_of(*, filename: str) -> str:
    """The extension of a file name, lower case and without the dot; empty when it has none."""
    return PurePath(filename).suffix.lower().removeprefix(".")
