from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import Engine

from app.api.action_routes import create_action_router
from app.api.application_routes import create_application_router
from app.api.assistant_routes import create_assistant_router
from app.api.event_routes import create_event_router
from app.api.preference_routes import create_preference_router
from app.api.profile_routes import create_profile_router
from app.api.routes import create_api_router
from app.api.synchronization_routes import create_synchronization_router
from app.application.clock import Clock
from app.application.language_models import (
    LanguageModelAdapter,
    LanguageModelGateway,
    LanguageModelProviderKind,
)
from app.application.local_creation import LocalCreationInterpreter
from app.config import Settings
from app.infrastructure import models  # noqa: F401
from app.infrastructure.clock import SystemClock
from app.infrastructure.database import (
    SessionFactory,
    create_database_engine,
    create_session_factory,
)
from app.infrastructure.dependencies import (
    create_action_service_dependency,
    create_application_service_dependency,
    create_assistant_service_dependency,
    create_event_service_dependency,
    create_preference_service_dependency,
    create_profile_service_dependency,
    create_synchronization_service_dependency,
    create_task_service_dependency,
)
from app.infrastructure.language_model import DisabledLanguageModelAdapter
from app.infrastructure.migrations_runner import upgrade_database
from app.infrastructure.ollama import OllamaLanguageModelAdapter


def create_app(
    settings: Settings,
    *,
    engine: Engine | None = None,
    session_factory: SessionFactory | None = None,
    clock: Clock | None = None,
    language_model: LanguageModelAdapter | None = None,
) -> FastAPI:
    """Construct an Aria API instance from explicit application dependencies."""
    database_engine = engine or create_database_engine(settings.database_url)
    sessions = session_factory or create_session_factory(database_engine)
    application_clock = clock or SystemClock(ZoneInfo(settings.time_zone))
    adapter = language_model
    if adapter is None and settings.local_model_enabled:
        adapter = OllamaLanguageModelAdapter(
            model=settings.local_model_name, timeout=settings.local_model_timeout_seconds
        )
    model_gateway = LanguageModelGateway(adapter or DisabledLanguageModelAdapter())
    creation_interpreter = (
        LocalCreationInterpreter(model_gateway)
        if settings.local_model_enabled
        and model_gateway.descriptor.kind is LanguageModelProviderKind.LOCAL
        else None
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        upgrade_database(database_engine)
        try:
            yield
        finally:
            database_engine.dispose()

    app = FastAPI(title="Project Aria API", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = database_engine
    app.state.session_factory = sessions
    app.state.clock = application_clock
    app.state.language_model = model_gateway

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    task_service_dependency = partial(
        create_task_service_dependency,
        sessions,
        application_clock,
    )
    app.include_router(create_api_router(task_service_dependency))
    action_service_dependency = partial(
        create_action_service_dependency,
        sessions,
        application_clock,
    )
    app.include_router(create_action_router(action_service_dependency))
    assistant_service_dependency = partial(
        create_assistant_service_dependency,
        sessions,
        application_clock,
        creation_interpreter,
    )
    app.include_router(create_assistant_router(assistant_service_dependency))
    event_service_dependency = partial(
        create_event_service_dependency,
        sessions,
        application_clock,
    )
    app.include_router(create_event_router(event_service_dependency))
    application_service_dependency = partial(
        create_application_service_dependency,
        sessions,
        application_clock,
    )
    app.include_router(create_application_router(application_service_dependency))
    preference_service_dependency = partial(
        create_preference_service_dependency,
        sessions,
        application_clock,
    )
    app.include_router(create_preference_router(preference_service_dependency))
    profile_service_dependency = partial(
        create_profile_service_dependency,
        sessions,
        application_clock,
    )
    app.include_router(create_profile_router(profile_service_dependency))
    synchronization_service_dependency = partial(
        create_synchronization_service_dependency,
        sessions,
        application_clock,
    )
    app.include_router(
        create_synchronization_router(synchronization_service_dependency)
    )
    return app

