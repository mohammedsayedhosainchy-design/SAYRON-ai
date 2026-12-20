"""SAYRON FastAPI backend entry point (Stage 3: Backend & Database).

Run locally from the backend/ directory:
    uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
"""

from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.agent import router as agent_router
from app.api.backups import router as backups_router
from app.api.browser import router as browser_router
from app.api.chat import router as chat_router
from app.api.computer import router as computer_router
from app.api.conversations import router as conversations_router
from app.api.files import router as files_router
from app.api.media import router as media_router
from app.api.memory import router as memory_router
from app.api.projects import router as projects_router
from app.api.routes import router as foundation_router
from app.api.routing import router as routing_router
from app.api.settings import router as settings_router
from app.api.tasks import router as tasks_router
from app.api.voice import router as voice_router
from app.api.workflows import router as workflows_router
from app.config import get_settings
from app.core.credentials import build_default_credential_store
from app.core.errors import register_exception_handlers
from app.core.logging_config import configure_logging
from app.core.security import is_allowed_host, verify_session_token
from app.db.database import Database
from app.modules.autonomous_agent import AutonomousAgentService
from app.modules.browser_automation import BrowserAutomationService
from app.modules.computer_operator import ComputerOperatorEngine
from app.modules.core_brain import CoreAIBrain
from app.modules.file_intelligence import FileIntelligenceService
from app.modules.media_studio import MediaStudioService
from app.modules.memory_knowledge import MemoryKnowledgeService
from app.modules.multi_model import MultiModelManager
from app.modules.voice_assistant import VoiceAssistantService
from app.modules.workflow_automation import WorkflowAutomationService
from app.services.chat_lock_service import ChatLockService
from app.services.conversations_service import ConversationsService
from app.services.files_service import FilesService
from app.services.projects_service import ProjectsService
from app.services.settings_service import SettingsService
from app.services.tasks_activity_service import TasksActivityService

PUBLIC_PATHS = {"/", "/api/v1/health", "/docs", "/openapi.json", "/redoc"}


def create_app() -> FastAPI:
    """Create and configure the SAYRON FastAPI application instance."""
    settings = get_settings()
    settings.ensure_directories()
    configure_logging(log_level=settings.log_level, log_file=settings.log_file)
    logger = logging.getLogger("sayron.main")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = settings
        app.state.started_at = datetime.now(timezone.utc)
        app.state.db = Database(settings.db_path, backups_dir=settings.backups_dir)

        logger.info(
            "Starting %s v%s (Stage 5, env=%s)",
            settings.app_name,
            settings.app_version,
            settings.env,
        )
        app.state.db.initialize()
        app.state.credential_store = build_default_credential_store()
        app.state.projects = ProjectsService(app.state.db)
        app.state.chat_lock = ChatLockService(app.state.db)
        app.state.conversations = ConversationsService(app.state.db)
        app.state.settings_svc = SettingsService(
            app.state.db, credential_store=app.state.credential_store
        )
        app.state.files = FilesService(
            app.state.db,
            managed_dir=settings.managed_files_dir,
            max_upload_bytes=settings.max_upload_bytes,
        )
        app.state.tasks_activity = TasksActivityService(app.state.db)

        app.state.settings_svc.seed_defaults()
        app.state.memory = MemoryKnowledgeService(
            db=app.state.db,
            settings_svc=app.state.settings_svc,
            conversations=app.state.conversations,
        )
        app.state.brain = CoreAIBrain(
            db=app.state.db,
            conversations=app.state.conversations,
            settings_svc=app.state.settings_svc,
            credential_store=app.state.credential_store,
            allow_paid_apis=settings.allow_paid_apis,
            memory_service=app.state.memory,
        )
        app.state.multi_model = MultiModelManager(
            db=app.state.db,
            settings_svc=app.state.settings_svc,
            credential_store=app.state.credential_store,
            brain=app.state.brain,
            allow_paid_apis=settings.allow_paid_apis,
        )
        app.state.multi_model.sync_brain_registry()
        app.state.computer_operator = ComputerOperatorEngine(
            brain=app.state.brain,
            db=app.state.db,
            memory_service=app.state.memory,
        )
        app.state.voice_assistant = VoiceAssistantService(
            brain=app.state.brain,
            computer_operator=app.state.computer_operator,
            db=app.state.db,
            memory_service=app.state.memory,
        )
        app.state.browser_automation = BrowserAutomationService(
            db=app.state.db,
            brain=app.state.brain,
            memory_service=app.state.memory,
            computer_operator=app.state.computer_operator,
        )
        app.state.file_intelligence = FileIntelligenceService(
            db=app.state.db,
            files_service=app.state.files,
            brain=app.state.brain,
            memory_service=app.state.memory,
            max_upload_bytes=settings.max_upload_bytes,
        )
        app.state.media_studio = MediaStudioService(
            db=app.state.db,
            storage_dir=settings.managed_files_dir / "media_studio",
            credential_store=app.state.credential_store,
            brain=app.state.brain,
            voice_assistant=app.state.voice_assistant,
            allow_paid_apis=settings.allow_paid_apis,
        )
        app.state.autonomous_agent = AutonomousAgentService(
            db=app.state.db,
            brain=app.state.brain,
            memory_service=app.state.memory,
            computer_operator=app.state.computer_operator,
            voice_assistant=app.state.voice_assistant,
            browser_service=app.state.browser_automation,
            file_intel_service=app.state.file_intelligence,
            media_service=app.state.media_studio,
        )
        app.state.workflow_automation = WorkflowAutomationService(
            db=app.state.db,
            brain=app.state.brain,
            memory_service=app.state.memory,
            computer_operator=app.state.computer_operator,
            voice_assistant=app.state.voice_assistant,
            browser_service=app.state.browser_automation,
            file_intel_service=app.state.file_intelligence,
            media_service=app.state.media_studio,
            agent_service=app.state.autonomous_agent,
        )
        app.state.db.record_event(
            event_type="backend_startup",
            severity="info",
            message=f"{settings.app_name} v{settings.app_version} started on {settings.host}:{settings.port}",
        )
        try:
            yield
        finally:
            try:
                app.state.workflow_automation.emergency_stop()
                app.state.workflow_automation.cleanup_privacy_session()
            except Exception as exc:
                logger.warning("Could not stop Workflow Automation on shutdown: %s", exc)
            try:
                app.state.autonomous_agent.emergency_stop()
            except Exception as exc:
                logger.warning("Could not stop Autonomous Agent on shutdown: %s", exc)
            try:
                app.state.browser_automation.close()
            except Exception as exc:
                logger.warning("Could not cleanly stop Browser Automation on shutdown: %s", exc)
            try:
                app.state.file_intelligence.cleanup_privacy_session()
                app.state.media_studio.cleanup_privacy_session()
                app.state.media_studio.cleanup_temp_files()
            except Exception as exc:
                logger.warning("Could not clean up temporary Stage 11/12 files: %s", exc)
            try:
                app.state.voice_assistant.interrupt()
            except Exception as exc:
                logger.warning("Could not interrupt Voice Assistant on shutdown: %s", exc)
            try:
                app.state.computer_operator.disconnect()
            except Exception as exc:
                logger.warning("Could not cleanly stop Computer Operator: %s", exc)
            try:
                app.state.db.record_event(
                    event_type="backend_shutdown",
                    severity="info",
                    message=f"{settings.app_name} shut down cleanly.",
                )
            except Exception as exc:
                logger.warning("Could not write shutdown event to SQLite: %s", exc)
            logger.info("%s stopped cleanly.", settings.app_name)

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="Local FastAPI backend and SQLite database for SAYRON Windows Desktop.",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "Authorization",
            "X-Request-ID",
            "X-SAYRON-Token",
            "X-SAYRON-Unlock-Token",
            "X-SAYRON-Lock-Passcode",
        ],
    )

    @app.middleware("http")
    async def security_and_context_middleware(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
        request.state.request_id = request_id

        host_header = request.headers.get("host", "")
        if not is_allowed_host(host_header):
            return JSONResponse(
                status_code=403,
                content={
                    "ok": False,
                    "error": {
                        "code": "forbidden_host",
                        "message": "Local backend accepts loopback host requests only.",
                        "request_id": request_id,
                    },
                },
            )

        if request.method != "OPTIONS" and request.url.path not in PUBLIC_PATHS:
            provided_token = request.headers.get("X-SAYRON-Token")
            if not verify_session_token(settings.session_token, provided_token):
                return JSONResponse(
                    status_code=401,
                    content={
                        "ok": False,
                        "error": {
                            "code": "unauthorized",
                            "message": "Missing or invalid local desktop session token.",
                            "request_id": request_id,
                        },
                    },
                )

        start = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        response.headers["X-Request-ID"] = request_id
        logger.debug(
            "%s %s -> %d (%.1f ms) [%s]",
            request.method,
            request.url.path,
            response.status_code,
            elapsed_ms,
            request_id,
        )
        return response

    register_exception_handlers(app)
    app.include_router(foundation_router)
    app.include_router(routing_router)
    app.include_router(memory_router)
    app.include_router(computer_router)
    app.include_router(agent_router)
    app.include_router(browser_router)
    app.include_router(voice_router)
    app.include_router(chat_router)
    app.include_router(conversations_router)
    app.include_router(projects_router)
    app.include_router(settings_router)
    app.include_router(files_router)
    app.include_router(media_router)
    app.include_router(tasks_router)
    app.include_router(workflows_router)
    app.include_router(backups_router)

    @app.get("/", tags=["root"])
    async def root() -> dict[str, object]:
        return {
            "service": settings.app_name,
            "version": settings.app_version,
            "stage": settings.stage,
            "health": "/api/v1/health",
            "docs": "/docs",
        }

    return app


app = create_app()
