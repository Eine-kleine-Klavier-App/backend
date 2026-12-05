"""Writing a whole result directory at once."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


@contextmanager
def staged_directory(*, output_dir: Path) -> Iterator[Path]:
    """A path to build a new directory at, moved to ``output_dir`` once the block succeeds.

    A run that fails half way leaves nothing behind, and an existing result is never written over.
    The path is not created, and its parent is a temporary directory for files that stay out of
    the result.
    """
    output_dir = output_dir.absolute()
    if output_dir.exists() or output_dir.is_symlink():
        raise ValueError(f"The output directory {output_dir} already exists.")

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".omr-", dir=output_dir.parent) as temporary:
        staged: Path = Path(temporary) / "result"
        yield staged
        # the block may have run for long enough for the directory to appear meanwhile
        if output_dir.exists() or output_dir.is_symlink():
            raise ValueError(f"The output directory {output_dir} already exists.")
        staged.rename(output_dir)
