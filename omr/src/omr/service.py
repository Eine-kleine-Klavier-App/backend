"""The recognition service: the app's import sends it a PDF and gets back the source score as
``recognize`` writes it, or ``{"refused": reason}``."""

import argparse
import asyncio
from functools import partial
from pathlib import Path
from typing import Protocol

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from omr.read.networks import Networks, load_networks
from omr.read.pdf import json_of, recognize_pdf
from piano_app.application.contracts.importing import ImportRefusedError, SourceScore


class Recognize(Protocol):
    def __call__(self, *, data: bytes) -> SourceScore: ...


def build_service(*, recognize: Recognize) -> FastAPI:
    """``POST /recognize`` with the PDF as the body: 200 with the source score, 422 with
    ``{"refused": reason}`` when the PDF cannot be read."""
    service: FastAPI = FastAPI(title="PDF recognition")
    # the networks take the whole machine; a PDF that comes meanwhile waits its turn
    busy: asyncio.Lock = asyncio.Lock()

    @service.post(path="/recognize")
    async def recognize_route(request: Request) -> Response:
        data: bytes = await request.body()
        async with busy:
            try:
                # a PDF takes minutes; a worker thread keeps the service answering
                score: SourceScore = await asyncio.to_thread(recognize, data=data)
            except ImportRefusedError as refused:
                return JSONResponse(status_code=422, content={"refused": refused.reason})
        return Response(content=json_of(score=score), media_type="application/json")

    return service


def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pixel-model", type=Path, required=True)
    parser.add_argument("--classifier", type=Path, required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8100)
    args: argparse.Namespace = parser.parse_args()
    networks: Networks = load_networks(pixel_model=args.pixel_model, classifier=args.classifier)
    uvicorn.run(
        build_service(recognize=partial(recognize_pdf, networks=networks)),
        host=args.host,
        port=args.port,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
