"""Export local solo piano scores for preparing optical recognition data."""

import argparse
import json
import re
import signal
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from omr.dataset.export.export_folder import verify_export
from omr.dataset.staged_directory import staged_directory

_SCORE_EXTENSIONS: frozenset[str] = frozenset({".mscz", ".mscx"})
_EXPORT_EXTENSIONS: tuple[str, ...] = ("pdf", "svg", "musicxml", "mpos")
# the name MuseScore's style takes, and the name the font goes by inside the PDF
_MUSIC_FONTS: dict[str, str] = {
    "Leland": "Leland",
    "Bravura": "Bravura",
    "MuseJazz": "MuseJazz",
    "Petaluma": "Petaluma",
    "Gonville": "Gootville",
    "Finale Maestro": "FinaleMaestro",
    "Finale Broadway": "FinaleBroadway",
}


def _export_scores(
    *, source_dir: Path, output_dir: Path, musescore: Path, music_font: str | None = None
) -> int:
    """Export and verify a batch, then publish it together in a new output directory."""
    if music_font is not None and music_font not in _MUSIC_FONTS:
        raise ValueError(f"The musical symbols font {music_font} is not supported.")
    sources: list[Path] = sorted(
        path
        for path in source_dir.resolve().iterdir()
        if path.suffix.lower() in _SCORE_EXTENSIONS and path.is_file()
    )
    if not sources:
        raise ValueError(f"No MSCZ or MSCX scores were found in {source_dir}.")
    names: set[str] = {path.stem.casefold() for path in sources}
    if len(names) != len(sources) or names & {".", ".."}:
        raise ValueError("The input scores must have distinct, valid output directory names.")

    aborted: bool
    detail: str
    with staged_directory(output_dir=output_dir) as batch:
        job: list[dict[str, str | list[str]]] = []
        for source in sources:
            directory: Path = batch / source.stem
            directory.mkdir(parents=True)
            outputs: list[str] = [
                str(directory / f"score.{suffix}") for suffix in _EXPORT_EXTENSIONS
            ]
            job.append({"in": str(source), "out": outputs})

        command: list[str] = [str(musescore), "-j", "/dev/stdin"]
        if music_font is not None:
            style: Path = batch.parent / "font.mss"
            document: ET.Element = ET.Element("museScore", version="4.00")
            ET.SubElement(ET.SubElement(document, "Style"), "musicalSymbolFont").text = music_font
            ET.ElementTree(document).write(style, encoding="utf-8", xml_declaration=True)
            command.extend(("--style", str(style)))
        result: subprocess.CompletedProcess[str] = subprocess.run(
            command,
            input=json.dumps(job),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )

        # MuseScore may abort while quitting, after every file is written: the files decide
        aborted = result.returncode == -signal.SIGABRT
        diagnostics: list[str] = (result.stderr.strip() or result.stdout.strip()).splitlines()
        detail = f": {diagnostics[0]}" if diagnostics else ""
        if result.returncode and not aborted:
            raise ValueError(f"MuseScore exited with status {result.returncode}{detail}.")

        # MuseScore draws with another font, and says nothing, when it cannot use the one asked
        embedded: re.Pattern[bytes] | None = None
        if music_font is not None:
            name: bytes = re.escape(_MUSIC_FONTS[music_font].encode())
            embedded = re.compile(rb"/BaseFont\s*/(?:[A-Z]{6}\+)?" + name + rb"(?![A-Za-z0-9_-])")
        for source in sources:
            try:
                verify_export(directory=batch / source.stem)
                pdf: Path = batch / source.stem / "score.pdf"
                if embedded is not None and not embedded.search(pdf.read_bytes()):
                    raise ValueError(f"The PDF is not drawn with {music_font}.")
            except (ET.ParseError, OSError, ValueError) as error:
                note: str = (
                    f" MuseScore exited with SIGABRT{detail}."
                    if aborted
                    else f" MuseScore said{detail}."
                    if detail
                    else ""
                )
                raise ValueError(f"{source.name}: {error}{note}") from error

    if aborted:
        print(
            f"MuseScore exited with SIGABRT{detail}. All exports passed verification.",
            file=sys.stderr,
        )
    return len(sources)


def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_dir", type=Path, help="folder containing MSCZ or MSCX files")
    parser.add_argument("output_dir", type=Path, help="new folder for the verified batch")
    parser.add_argument("--musescore", type=Path, required=True, help="path to the MuseScore CLI")
    parser.add_argument("--music-font", choices=_MUSIC_FONTS, help="musical symbols font to export")
    args: argparse.Namespace = parser.parse_args()

    try:
        count: int = _export_scores(
            source_dir=args.source_dir,
            output_dir=args.output_dir,
            musescore=args.musescore,
            music_font=args.music_font,
        )
    except (OSError, ValueError) as error:
        print(f"Export failed: {error}", file=sys.stderr)
        return 1

    print(f"Exported {count} scores to {args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
