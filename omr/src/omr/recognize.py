"""Recognize a PDF of piano music and write its ``SourceScore`` as JSON, or
``{"refused": reason}`` when it cannot be imported."""

import argparse
import json
from pathlib import Path

from omr.read.networks import Networks, load_networks
from omr.read.pdf import json_of, recognize_pdf
from piano_app.application.contracts.importing import ImportRefusedError


def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--pixel-model", type=Path, required=True)
    parser.add_argument("--classifier", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="the JSON file to write")
    args: argparse.Namespace = parser.parse_args()
    networks: Networks = load_networks(pixel_model=args.pixel_model, classifier=args.classifier)

    written: str
    try:
        written = json_of(score=recognize_pdf(data=args.pdf.read_bytes(), networks=networks))
    except ImportRefusedError as refused:
        written = json.dumps({"refused": refused.reason})
    args.output.write_text(written, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
