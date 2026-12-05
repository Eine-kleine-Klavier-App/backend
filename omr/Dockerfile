# syntax=docker/dockerfile:1

# The PDF recognition service; the backend's import posts PDFs to it (OMR_URL).
# Built from the repository root: the service reads the import's types from src/piano_app.

# --- builder: install the recognition path into an isolated venv -------------------
FROM python:3.14-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PATH="/opt/venv/bin:$PATH"

RUN python -m venv /opt/venv && pip install --upgrade pip

WORKDIR /build

# only the recognition path goes into the package: the data, training and checks stay out
COPY omr/pyproject.toml ./omr/pyproject.toml
COPY omr/src/omr/__init__.py omr/src/omr/service.py ./omr/src/omr/
COPY omr/src/omr/read ./omr/src/omr/read
RUN pip install ./omr

# --- runtime: the venv, the weights and the import's types -------------------------
FROM python:3.14-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONPATH=/app/backend

WORKDIR /app

# The weights of a GitHub release, fixed by their checksums: new weights are a new release.
# The folder is made first: one made by ADD would get the files' mode, which cannot be entered.
RUN mkdir /models
ADD --checksum=sha256:574ba3fab5f8787694ff5949b2d269c96efb9ab886ca9f8bd79b25294ffbaf26 --chmod=644 \
    https://github.com/Eine-kleine-Klavier-App/backend/releases/download/omr-models-1/full-2.onnx \
    /models/full-2.onnx
ADD --checksum=sha256:7821e05a30059bd0e0a36109956d2302ac1db7bc39b0b00ca3fa5d2401700992 --chmod=644 \
    https://github.com/Eine-kleine-Klavier-App/backend/releases/download/omr-models-1/signs-3-calibrated.onnx \
    /models/signs-3-calibrated.onnx

COPY --from=builder /opt/venv /opt/venv

# the backend's import types only: the packages above them are empty, nothing else is loaded
COPY src/piano_app/__init__.py ./backend/piano_app/__init__.py
COPY src/piano_app/application/__init__.py ./backend/piano_app/application/__init__.py
COPY src/piano_app/application/contracts/__init__.py ./backend/piano_app/application/contracts/__init__.py
COPY src/piano_app/application/contracts/importing ./backend/piano_app/application/contracts/importing

RUN groupadd --system app && useradd --system --gid app --home-dir /app app

USER app

EXPOSE 8100

HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8100/openapi.json', timeout=2)" || exit 1

CMD ["python", "-m", "omr.service", \
     "--pixel-model", "/models/full-2.onnx", \
     "--classifier", "/models/signs-3-calibrated.onnx", \
     "--host", "0.0.0.0"]
