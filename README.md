# Piano App — Backend

FastAPI backend for the piano notation editor: the score model, the mutation
engine that edits it, Google Sign-In auth, and a two-tier draft store
(Redis hot, Postgres cold) for edits in progress. The frontend is the sibling
repository `PianoAppFrontend`.

## Run locally

There is exactly one instance of each service. Before starting anything:

```bash
make status
```

What already listens on a port is used, not started a second time.

| What | Port | Started by |
|---|---|---|
| Backend API | 8000 | `make run` (or `make full`) |
| PDF recognition (`omr`) | 8100 | `make run-omr` (or `make full`) |
| Frontend (Vite) | 5173 | `npm run dev` in `PianoAppFrontend` (or `make full`) |
| System Postgres | 5434 | `make infra` |
| Draft Postgres | 5433 | `make infra` |
| Redis | 6380 | `make infra` |

Redis is on 6380 because 6379 is usually taken by a Redis installed on the
machine. The data ports are published on `127.0.0.1` only.

### Backend and frontend on the host

Needs Python 3.14, Node, and Docker with Compose (for the data services).

```bash
python -m venv .venv
.venv/bin/pip install -e ".[dev]"
cp .env.example .env
```

Fill `.env` (see [Configuration](#configuration)), then:

```bash
make infra
make migrate
make run
```

`make up` runs the three in one go. In `PianoAppFrontend`: `npm install`, then
`npm run dev`. Ctrl-C stops the API and leaves the containers running;
`make down` removes them.

### Everything in containers

```bash
make full
```

Builds and starts the backend and the frontend next to the data services, and
applies the migrations (`entrypoint.sh`). The frontend is the Vite dev server
with the sources mounted, so edits show up at once. Ports 8000 and 5173 must
be free, so stop a native backend or `npm run dev` first. `make down` stops
everything.

The containers get their connection settings from `docker-compose.yml`
(service names instead of `localhost`); `.env` supplies the rest, such as
auth and CORS.

### PDF recognition

A PDF import posts the file to a separate service, the project in `omr/`
(its own `pyproject.toml` and environment). On the host:

```bash
python -m venv omr/.venv
omr/.venv/bin/pip install -e omr
omr/.venv/bin/pip install --no-deps -e .
make run-omr
```

`make run-omr` loads the two networks from `~/PianoAppData/omr/models`
(`OMR_MODELS`); `make full` builds the service's image with the weights of the
GitHub release `omr-models-1`. Training and the checks of recognition also need
`--group omr/pyproject.toml:train --group omr/pyproject.toml:dev`. Without the
service a PDF import fails with "try again later"; MusicXML is not affected.

## Configuration

Settings are read from environment variables by
[`settings/models.py`](src/piano_app/bootstrap/settings/models.py);
[`.env.example`](.env.example) documents each one. `DATABASE_URL` and
`JWT_SECRET` (at least 64 bytes) are required.

Local values for the data services started by `make infra`:

```
DRAFT_HISTORY_BACKEND=tiered
DATABASE_URL=postgresql+asyncpg://piano:piano@localhost:5434/piano
DRAFT_DATABASE_URL=postgresql+asyncpg://piano_drafts:piano_drafts@localhost:5433/piano_drafts
REDIS_URL=redis://localhost:6380/0
```

`DRAFT_HISTORY_BACKEND` is `tiered` (Redis hot tier plus a Postgres cold
archive) for real work. `memory` keeps drafts in the process and needs no
services; it is for tests only.

## Data and migrations

The Postgres data lives in the Docker volumes `pianoappbackend_postgres-data`
and `pianoappbackend_draft-postgres-data`. They are the only copy of the local
data: never run `docker compose down -v` and never remove them.

Two Alembic setups, one per database; `make migrate` applies both:

```bash
.venv/bin/alembic upgrade head
.venv/bin/alembic -c alembic-draft.ini upgrade head
```

## Checks

```bash
make check
```

Runs `ruff`, `mypy --strict` and `pytest`. CI runs the same set on every push
and pull request, plus a Docker build of the backend image
([`ci.yml`](.github/workflows/ci.yml)). `make lint`, `make typecheck` and
`make test` run them one by one. `make check-omr` runs `mypy --strict` and
`pytest` of the recognition project, as the CI job `ml` does.

## Layout

```
src/piano_app/
  domain/       score document model and mutation engine
  application/  use cases and ports
  adapters/     inbound HTTP, outbound Postgres/Redis/codecs
  bootstrap/    settings and DI container (FastAPI assembly)
alembic/        migrations for system data (canon scores + auth)
alembic_draft/  migrations for the draft cold archive
omr/            PDF recognition: the service, training and checks (own project)
scripts/        the whole PDF import measured against its labels
docs/           design notes
```
