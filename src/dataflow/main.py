import asyncio
import hmac
import logging
import secrets
import time
from contextlib import asynccontextmanager
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse

from dataflow import store
from dataflow.config import Settings, get_settings
from dataflow.schemas import ExtractionRequest, LoginRequest, SourceCreate
from dataflow.security import normalize_hostname, validate_new_source
from dataflow.service import collect

logger = logging.getLogger("dataflow")


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if app_settings.is_production:
            if len(app_settings.dashboard_password) < 24:
                raise RuntimeError(
                    "DATAFLOW_DASHBOARD_PASSWORD must contain at least 24 characters in production."
                )
            if not app_settings.secure_cookies:
                raise RuntimeError("DATAFLOW_SECURE_COOKIES must be true in production.")
        store.initialize(app_settings)
        app.state.settings = app_settings
        app.state.extraction_semaphore = asyncio.Semaphore(
            app_settings.max_concurrent_extractions
        )
        yield

    application = FastAPI(
        title="DataFlow API",
        description="A protected data collection workspace with an auditable extraction history.",
        version="1.0.0",
        docs_url=None if app_settings.is_production else "/docs",
        redoc_url=None if app_settings.is_production else "/redoc",
        lifespan=lifespan,
    )

    @application.middleware("http")
    async def security_headers(request: Request, call_next):
        origin = request.headers.get("origin")
        if origin and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            configured_origins = {
                item.rstrip("/") for item in request.app.state.settings.trusted_origins
            }
            forwarded_host = request.headers.get("x-forwarded-host", "")
            request_host = (
                forwarded_host.split(",")[0].strip().lower()
                or request.headers.get("host", "").lower()
            )
            origin_host = urlsplit(origin).netloc.lower()
            configured = origin.rstrip("/") in configured_origins
            same_host = origin_host == request_host
            if not (configured or same_host):
                return JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content={"detail": "Cross-origin state-changing requests are not allowed."},
                )
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Cache-Control"] = "no-store"
        return response

    def current_user(request: Request) -> str:
        token = request.cookies.get("dataflow_session")
        if not token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Sign in to continue.",
            )
        session = store.get_session(request.app.state.settings, token)
        if session is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Your session has expired. Sign in again.",
            )
        return session["username"]

    AuthenticatedUser = Annotated[str, Depends(current_user)]

    @application.get("/health", tags=["Operations"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @application.get("/health/ready", tags=["Operations"])
    async def readiness(request: Request) -> dict[str, str]:
        try:
            with store.connection(request.app.state.settings) as conn:
                conn.execute("SELECT 1").fetchone()
        except Exception as exc:
            logger.exception("Readiness check failed")
            raise HTTPException(status_code=503, detail="Database is unavailable.") from exc
        return {"status": "ready", "database": "available"}

    @application.post("/api/v1/auth/login", tags=["Authentication"])
    async def login(
        payload: LoginRequest,
        request: Request,
        response: Response,
    ) -> dict[str, str]:
        config = request.app.state.settings
        retry_after = store.login_retry_after(config, payload.username)
        if retry_after > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed sign-in attempts. Try again later.",
                headers={"Retry-After": str(retry_after)},
            )

        valid_username = hmac.compare_digest(
            payload.username.encode("utf-8"),
            config.dashboard_username.encode("utf-8"),
        )
        valid_password = hmac.compare_digest(
            payload.password.encode("utf-8"),
            config.dashboard_password.encode("utf-8"),
        )
        authenticated = bool(config.dashboard_password and valid_username and valid_password)
        store.record_login_attempt(config, payload.username, authenticated)
        if not authenticated:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid username or password.",
            )

        token = secrets.token_urlsafe(32)
        store.create_session(config, token, config.dashboard_username)
        response.set_cookie(
            key="dataflow_session",
            value=token,
            httponly=True,
            secure=config.secure_cookies,
            samesite="lax",
            max_age=config.session_ttl_hours * 3600,
            path="/",
        )
        return {"username": config.dashboard_username}

    @application.post("/api/v1/auth/logout", tags=["Authentication"])
    async def logout(request: Request, response: Response) -> dict[str, bool]:
        token = request.cookies.get("dataflow_session")
        if token:
            store.delete_session(request.app.state.settings, token)
        response.delete_cookie(
            key="dataflow_session",
            path="/",
            httponly=True,
            secure=request.app.state.settings.secure_cookies,
            samesite="lax",
        )
        return {"success": True}

    @application.get("/api/v1/auth/me", tags=["Authentication"])
    async def me(username: AuthenticatedUser) -> dict[str, str]:
        return {"username": username}

    @application.get("/api/v1/overview", tags=["Dashboard"])
    async def get_overview(
        request: Request,
        _username: AuthenticatedUser,
    ) -> dict:
        return store.overview(request.app.state.settings)

    @application.get("/api/v1/sources", tags=["Sources"])
    async def get_sources(
        request: Request,
        _username: AuthenticatedUser,
    ) -> list[dict]:
        return store.list_sources(request.app.state.settings)

    @application.post(
        "/api/v1/sources",
        status_code=status.HTTP_201_CREATED,
        tags=["Sources"],
    )
    async def add_source(
        payload: SourceCreate,
        request: Request,
        _username: AuthenticatedUser,
    ) -> dict:
        hostname = await asyncio.to_thread(validate_new_source, payload.hostname)
        try:
            return store.create_source(
                request.app.state.settings,
                payload.name,
                hostname,
            )
        except Exception as exc:
            if "UNIQUE constraint failed" in str(exc):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="A source with this hostname already exists.",
                ) from exc
            raise

    @application.patch("/api/v1/sources/{source_id}", tags=["Sources"])
    async def set_source_enabled(
        source_id: str,
        request: Request,
        _username: AuthenticatedUser,
        enabled: bool = Query(...),
    ) -> dict[str, bool]:
        updated = store.update_source_enabled(
            request.app.state.settings,
            source_id,
            enabled,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Source not found.")
        return {"success": True}

    @application.delete("/api/v1/sources/{source_id}", tags=["Sources"])
    async def disable_source(
        source_id: str,
        request: Request,
        _username: AuthenticatedUser,
    ) -> dict[str, bool]:
        updated = store.delete_source(request.app.state.settings, source_id)
        if not updated:
            raise HTTPException(status_code=404, detail="Source not found.")
        return {"success": True}

    @application.post(
        "/api/v1/extractions",
        status_code=status.HTTP_201_CREATED,
        tags=["Extractions"],
    )
    async def create_extraction(
        payload: ExtractionRequest,
        request: Request,
        _username: AuthenticatedUser,
    ) -> dict:
        config = request.app.state.settings
        source_url = str(payload.url)
        try:
            hostname = normalize_hostname(urlsplit(source_url).hostname or "")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid source hostname.") from exc
        source = store.get_enabled_source(config, hostname)
        if source is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Add and enable this hostname in Sources before extracting from it.",
            )

        run = store.create_run(config, source["id"], source_url)
        started = time.perf_counter()
        try:
            async with request.app.state.extraction_semaphore:
                result = await collect(source_url, source["hostname"], config)
            duration_ms = round((time.perf_counter() - started) * 1000)
            store.finish_run(
                config,
                run["id"],
                status="succeeded",
                duration_ms=duration_ms,
                result=result,
            )
        except asyncio.CancelledError:
            duration_ms = round((time.perf_counter() - started) * 1000)
            store.finish_run(
                config,
                run["id"],
                status="failed",
                duration_ms=duration_ms,
                error="The extraction request was cancelled.",
            )
            raise
        except HTTPException as exc:
            duration_ms = round((time.perf_counter() - started) * 1000)
            store.finish_run(
                config,
                run["id"],
                status="failed",
                duration_ms=duration_ms,
                error=str(exc.detail),
            )
            raise
        except Exception as exc:
            logger.exception("Unexpected extraction failure for run %s", run["id"])
            duration_ms = round((time.perf_counter() - started) * 1000)
            store.finish_run(
                config,
                run["id"],
                status="failed",
                duration_ms=duration_ms,
                error="An unexpected extraction error occurred.",
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="An unexpected extraction error occurred.",
            ) from exc

        saved = store.get_run(config, run["id"])
        return saved or {"id": run["id"], "status": "succeeded"}

    @application.get("/api/v1/extractions", tags=["Extractions"])
    async def get_extractions(
        request: Request,
        _username: AuthenticatedUser,
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        run_status: str | None = Query(default=None, alias="status"),
        query: str | None = Query(default=None, max_length=200),
    ) -> dict:
        if run_status not in {None, "succeeded", "failed", "running"}:
            raise HTTPException(status_code=422, detail="Invalid status filter.")
        items, total = store.list_runs(
            request.app.state.settings,
            limit=limit,
            offset=offset,
            status=run_status,
            query=query.strip() if query else None,
        )
        return {"items": items, "total": total, "limit": limit, "offset": offset}

    @application.get("/api/v1/extractions/{run_id}", tags=["Extractions"])
    async def get_extraction(
        run_id: str,
        request: Request,
        _username: AuthenticatedUser,
    ) -> dict:
        run = store.get_run(request.app.state.settings, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Extraction not found.")
        return run

    @application.delete("/api/v1/extractions/{run_id}", tags=["Extractions"])
    async def remove_extraction(
        run_id: str,
        request: Request,
        _username: AuthenticatedUser,
    ) -> dict[str, bool]:
        if not store.delete_run(request.app.state.settings, run_id):
            raise HTTPException(status_code=404, detail="Extraction not found.")
        return {"success": True}

    @application.get("/api/v1/settings", tags=["Settings"])
    async def get_settings_view(
        request: Request,
        _username: AuthenticatedUser,
    ) -> dict:
        config = request.app.state.settings
        return {
            "environment": config.environment,
            "request_timeout_seconds": config.request_timeout_seconds,
            "max_response_bytes": config.max_response_bytes,
            "max_concurrent_extractions": config.max_concurrent_extractions,
            "session_ttl_hours": config.session_ttl_hours,
            "secure_cookies": config.secure_cookies,
            "storage": "SQLite",
            "api_version": "v1",
        }

    return application


app = create_app()
