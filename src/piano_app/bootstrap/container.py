import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import timedelta

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from piano_app.adapters.inbound.http import (
    CurrentUser,
    CurrentUserOptional,
    build_authors_router,
    build_draft_router,
    build_edit_router,
    build_save_router,
    build_scores_router,
    build_session_router,
    register_exception_handlers,
)
from piano_app.adapters.inbound.http.score.collection.router import build_collection_router
from piano_app.adapters.inbound.http.score.import_score import build_import_router
from piano_app.adapters.inbound.http.score.manage.router import build_manage_router
from piano_app.adapters.inbound.http.score.playback.saved_router import build_saved_playback_router
from piano_app.adapters.outbound.auth import JWTAccessTokenService, ScryptPasswordHasher
from piano_app.adapters.outbound.google import GoogleIdentityVerifier
from piano_app.adapters.outbound.importers.musicxml.reader import MusicXmlReader
from piano_app.adapters.outbound.importers.pdf.reader import PdfReader
from piano_app.adapters.outbound.importers.routing import RoutingScoreReader
from piano_app.adapters.outbound.in_memory.draft_storage import InMemoryDraftStorage
from piano_app.adapters.outbound.postgres.draft import PostgresDraftArchive
from piano_app.adapters.outbound.postgres.engine import create_engine as create_pg_engine
from piano_app.adapters.outbound.postgres.engine import create_session_factory
from piano_app.adapters.outbound.postgres.system.auth import PostgresAuthUoWFactory
from piano_app.adapters.outbound.postgres.system.score import PostgresScoreUoWFactory
from piano_app.adapters.outbound.redis.client import create_client as create_redis_client
from piano_app.adapters.outbound.redis.draft_storage import RedisDraftStorage
from piano_app.adapters.outbound.shared.codec import ScoreDocumentCodec
from piano_app.adapters.outbound.tiered_draft_storage import TieredDraftStorage
from piano_app.application.ports import DraftHistory, ScoreUoWFactory
from piano_app.application.ports.importing import ScoreFormatReader
from piano_app.application.ports.score import DraftStorage
from piano_app.application.use_cases.auth import AuthService
from piano_app.application.use_cases.score import (
    SaveScoreService,
    ScoreCatalogService,
    ScoreEditService,
)
from piano_app.application.use_cases.score.collection.service import CollectionService
from piano_app.application.use_cases.score.draft.service import DraftService
from piano_app.application.use_cases.score.import_score.builder import ScoreBuilder
from piano_app.application.use_cases.score.import_score.compare import ScoreComparer
from piano_app.application.use_cases.score.import_score.jobs import ImportJobs
from piano_app.application.use_cases.score.import_score.service import ImportService
from piano_app.application.use_cases.score.manage.service import ScoreManageService
from piano_app.application.use_cases.score.playback.saved_score import SavedScorePlaybackService
from piano_app.application.use_cases.score.shared.draft_history import DraftHistoryService
from piano_app.domain.score.document.services.mutation import (
    MutationCompiler,
    MutationEngine,
    build_compiler,
    build_engine,
)

from .settings import DraftHistoryBackend, Settings, load_settings

_LOG: logging.Logger = logging.getLogger(__name__)


def build_draft_storage(*, settings: Settings, stack: AsyncExitStack) -> DraftStorage:
    """Constructs the configured draft-storage adapter, per ``settings.DRAFT_HISTORY_BACKEND``
    (in-memory by default), and registers ITS OWN cleanup on ``stack`` right here — the
    caller (``build_app``) never inspects the returned adapter's type or reaches for a
    connection it doesn't know about; each backend owns both its construction and its
    teardown as one unit. TIERED owns a dedicated Postgres engine for its cold archive;
    it never receives the system database's session factory. MEMORY registers nothing."""
    match settings.DRAFT_HISTORY_BACKEND:
        case DraftHistoryBackend.MEMORY:
            return InMemoryDraftStorage()
        case DraftHistoryBackend.REDIS:
            assert settings.REDIS_URL is not None, "REDIS draft history needs REDIS_URL set."
            client: Redis = create_redis_client(database_url=settings.REDIS_URL)
            storage: RedisDraftStorage = RedisDraftStorage(client=client)
            stack.push_async_callback(storage.aclose)
            return storage
        case DraftHistoryBackend.TIERED:
            assert settings.DRAFT_DATABASE_URL is not None, (
                "TIERED draft history needs DRAFT_DATABASE_URL set."
            )
            assert settings.REDIS_URL is not None, "TIERED draft history needs REDIS_URL set."
            draft_engine: AsyncEngine = create_pg_engine(database_url=settings.DRAFT_DATABASE_URL)
            stack.push_async_callback(draft_engine.dispose)
            draft_session_factory: async_sessionmaker[AsyncSession] = create_session_factory(
                engine=draft_engine
            )
            cache: RedisDraftStorage = RedisDraftStorage(
                client=create_redis_client(database_url=settings.REDIS_URL),
                remember_deleted=True,
            )
            stack.push_async_callback(cache.aclose)
            archive: PostgresDraftArchive = PostgresDraftArchive(
                session_factory=draft_session_factory
            )
            tiered: TieredDraftStorage = TieredDraftStorage(archive=archive, cache=cache)
            stack.push_async_callback(tiered.aclose)
            return tiered


def build_score_reader(*, settings: Settings, stack: AsyncExitStack) -> ScoreFormatReader:
    """The reader of every format this deployment can import: MusicXML always, PDF when the
    settings give the recognition service's address. The service's client is closed on
    ``stack``."""
    reader: RoutingScoreReader = RoutingScoreReader()
    reader.register(reader=MusicXmlReader())
    if not settings.OMR_URL:
        _LOG.warning("PDF import is off: OMR_URL is empty.")
        return reader

    client: httpx.AsyncClient = httpx.AsyncClient(
        base_url=settings.OMR_URL, timeout=settings.OMR_TIMEOUT_SECONDS
    )
    stack.push_async_callback(client.aclose)
    reader.register(reader=PdfReader(client=client))
    return reader


def build_pg_engine(*, settings: Settings, stack: AsyncExitStack) -> AsyncEngine:
    """Constructs the system Postgres engine used by auth and canon-score storage.

    The tiered draft backend owns a separate engine pointed at ``DRAFT_DATABASE_URL``.
    Construction is lazy; disposal is registered on the application's exit stack.
    """
    engine: AsyncEngine = create_pg_engine(database_url=settings.DATABASE_URL)
    stack.push_async_callback(engine.dispose)
    return engine


def build_score_uow_factory(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    codec: ScoreDocumentCodec,
) -> ScoreUoWFactory:
    """Constructs the canon-storage (score) unit-of-work factory. Always Postgres — a
    score repository has no non-Postgres fallback, unlike draft history."""
    return PostgresScoreUoWFactory(session_factory=session_factory, codec=codec)


def build_app(*, settings: Settings | None = None) -> FastAPI:
    resolved_settings: Settings = settings or load_settings()
    codec: ScoreDocumentCodec = ScoreDocumentCodec()

    # every resource-owning builder below registers its own cleanup on this stack, at
    # the point where it's constructed — build_app never inspects what it got back to
    # decide whether/how to close it (see build_pg_engine / build_draft_storage).
    stack: AsyncExitStack = AsyncExitStack()

    pg_engine: AsyncEngine = build_pg_engine(settings=resolved_settings, stack=stack)
    session_factory: async_sessionmaker[AsyncSession] = create_session_factory(engine=pg_engine)

    access_tokens: JWTAccessTokenService = JWTAccessTokenService(
        secret=resolved_settings.JWT_SECRET.get_secret_value(),
        issuer=resolved_settings.JWT_ISSUER,
        audience=resolved_settings.JWT_AUDIENCE,
        ttl=timedelta(seconds=resolved_settings.JWT_ACCESS_TTL_SECONDS),
    )
    auth_service: AuthService = AuthService(
        identity_verifier=GoogleIdentityVerifier(
            allowed_audiences=frozenset(resolved_settings.GOOGLE_CLIENT_IDS)
        ),
        password_hasher=ScryptPasswordHasher(),
        auth_uow_factory=PostgresAuthUoWFactory(
            session_factory=session_factory,
            refresh_token_ttl=timedelta(seconds=resolved_settings.AUTH_REFRESH_TTL_SECONDS),
        ),
        access_tokens=access_tokens,
    )
    current_user: CurrentUser = CurrentUser(service=auth_service)
    current_user_optional: CurrentUserOptional = CurrentUserOptional(service=auth_service)

    engine: MutationEngine = build_engine()
    compiler: MutationCompiler = build_compiler()
    history: DraftHistory = DraftHistoryService(
        storage=build_draft_storage(settings=resolved_settings, stack=stack), codec=codec
    )
    edit_service: ScoreEditService = ScoreEditService(
        engine=engine, compiler=compiler, history=history
    )

    score_uow_factory: ScoreUoWFactory = build_score_uow_factory(
        session_factory=session_factory, codec=codec
    )
    draft_service: DraftService = DraftService(storage=history, score_uow_factory=score_uow_factory)
    save_service: SaveScoreService = SaveScoreService(
        storage=history, score_uow_factory=score_uow_factory
    )
    catalog_service: ScoreCatalogService = ScoreCatalogService(score_uow_factory=score_uow_factory)
    manage_service: ScoreManageService = ScoreManageService(score_uow_factory=score_uow_factory)
    collection_service: CollectionService = CollectionService(score_uow_factory=score_uow_factory)
    import_service: ImportService = ImportService(
        storage=history,
        reader=build_score_reader(settings=resolved_settings, stack=stack),
        builder=ScoreBuilder(engine=engine, compiler=compiler),
        comparer=ScoreComparer(),
        jobs=ImportJobs(),
    )
    saved_playback_service = SavedScorePlaybackService(score_uow_factory=score_uow_factory)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # runs on the real (uvicorn/ASGI-server) event loop, unlike a bare asyncio.run()
        # at import time, which would bind connections to a loop that's closed by the
        # time requests actually arrive.
        try:
            yield
        finally:
            await stack.aclose()

    app: FastAPI = FastAPI(title="Piano App", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(resolved_settings.CORS_ORIGINS),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_exception_handlers(app=app)
    app.include_router(
        build_session_router(
            service=auth_service,
            current_user=current_user,
            refresh_cookie_secure=resolved_settings.AUTH_REFRESH_COOKIE_SECURE,
            refresh_cookie_samesite=resolved_settings.AUTH_REFRESH_COOKIE_SAMESITE,
            refresh_cookie_max_age=resolved_settings.AUTH_REFRESH_TTL_SECONDS,
        )
    )
    app.include_router(
        build_scores_router(
            service=catalog_service,
            current_user=current_user,
            current_user_optional=current_user_optional,
        )
    )
    app.include_router(build_authors_router(service=catalog_service))
    app.include_router(build_draft_router(service=draft_service, current_user=current_user))
    app.include_router(
        build_import_router(
            service=import_service,
            current_user=current_user,
            max_upload_bytes=resolved_settings.IMPORT_MAX_UPLOAD_BYTES,
        )
    )
    app.include_router(build_edit_router(service=edit_service, current_user=current_user))
    app.include_router(build_save_router(service=save_service, current_user=current_user))
    app.include_router(build_manage_router(service=manage_service, current_user=current_user))
    app.include_router(
        build_collection_router(service=collection_service, current_user=current_user)
    )
    app.include_router(
        build_saved_playback_router(
            service=saved_playback_service, current_user_optional=current_user_optional
        )
    )
    return app
