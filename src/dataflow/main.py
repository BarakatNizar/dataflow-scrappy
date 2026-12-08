import asyncio
import json
import logging
import time
import urllib.parse
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from dataflow import store
from dataflow.config import Settings, get_settings
from dataflow.outbox import run_outbox_dispatcher
from dataflow.queueing import create_queue, encrypt_queue_payload
from dataflow.schemas import (
    ApiKeyCreate,
    ExtractionRequest,
    LoginRequest,
    MemberCreate,
    MemberRoleUpdate,
    PasswordChangeRequest,
    SourceCreate,
    WorkspaceCreate,
)
from dataflow.security import (
    generate_session_token,
    normalize_hostname,
    sanitize_url,
    timestamp,
    utc_now,
    validate_new_source,
)
from dataflow.service import collect

logger = logging.getLogger("dataflow")


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if app_settings.is_production:
            if not app_settings.secure_cookies:
                raise RuntimeError("DATAFLOW_SECURE_COOKIES must be true in production.")
            if not app_settings.trusted_origins:
                raise RuntimeError(
                    "DATAFLOW_TRUSTED_ORIGINS must contain the public dashboard "
                    "origin in production."
                )
        await run_in_threadpool(store.initialize, app_settings)
        app.state.settings = app_settings
        app.state.queue = create_queue(app_settings)
        app.state.extraction_semaphore = asyncio.Semaphore(
            app_settings.max_concurrent_extractions
        )
        app.state.outbox_dispatcher_task = None
        if app.state.queue.durable:
            app.state.outbox_dispatcher_task = asyncio.create_task(
                run_outbox_dispatcher(app_settings, app.state.queue)
            )
        try:
            yield
        finally:
            if app.state.outbox_dispatcher_task is not None:
                app.state.outbox_dispatcher_task.cancel()
                try:
                    await app.state.outbox_dispatcher_task
                except asyncio.CancelledError:
                    pass

    application = FastAPI(
        title="DataFlow API",
        description="A secure, workspace-based data collection platform.",
        version="2.0.0",
        docs_url=None if app_settings.is_production else "/docs",
        redoc_url=None if app_settings.is_production else "/redoc",
        openapi_url=None if app_settings.is_production else "/openapi.json",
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
            origin_host = urllib.parse.urlsplit(origin).netloc.lower()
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
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        if request.app.state.settings.is_production:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    async def current_identity(request: Request) -> dict:
        authorization = request.headers.get("authorization", "")
        if authorization.lower().startswith("bearer "):
            raw_key = authorization[7:].strip()
            identity = await run_in_threadpool(
                store.authenticate_api_key,
                request.app.state.settings,
                raw_key,
            )
            if identity is None:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="The API key is invalid, expired, or revoked.",
                )
            return identity

        token = request.cookies.get(request.app.state.settings.cookie_name)
        if not token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Sign in to continue.",
            )
        identity = await run_in_threadpool(
            store.get_session,
            request.app.state.settings,
            token,
        )
        if identity is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Your session has expired. Sign in again.",
            )
        return identity

    Authenticated = Annotated[dict, Depends(current_identity)]

    async def administrator(identity: Authenticated) -> dict:
        if identity.get("api_key_id") or identity.get("role") not in {"owner", "admin"}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Workspace administrator permission is required.",
            )
        return identity

    Administrator = Annotated[dict, Depends(administrator)]

    def require_scope(identity: dict, scope: str) -> None:
        scopes = identity.get("scopes")
        if scopes is not None and scope not in scopes:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"The API key does not have the {scope} scope.",
            )

    async def audit(
        identity: dict,
        action: str,
        resource_type: str,
        resource_id: str | None = None,
        metadata: dict | None = None,
    ) -> None:
        await run_in_threadpool(
            store.record_audit,
            app_settings,
            identity["workspace_id"],
            identity.get("user_id"),
            action,
            resource_type,
            resource_id,
            metadata,
        )

    @application.get("/health", tags=["Operations"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @application.get("/health/ready", tags=["Operations"])
    async def readiness() -> dict[str, str]:
        try:
            await run_in_threadpool(store.health_check, app_settings)
        except Exception as exc:
            logger.exception("Readiness check failed")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="The configured database is unavailable.",
            ) from exc
        return {
            "status": "ready",
            "database": store.runtime_settings(app_settings)["database"],
        }

    @application.post("/api/v1/auth/login", tags=["Authentication"])
    async def login(
        payload: LoginRequest,
        request: Request,
        response: Response,
    ) -> dict[str, str]:
        remote_ip = request.client.host if request.client else None
        retry_after = await run_in_threadpool(
            store.login_retry_after,
            app_settings,
            payload.username,
            remote_ip,
        )
        if retry_after > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed sign-in attempts. Try again later.",
                headers={"Retry-After": str(retry_after)},
            )

        identity = await run_in_threadpool(
            store.authenticate_password,
            app_settings,
            payload.username,
            payload.password,
            remote_ip,
        )
        if identity is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid username or password.",
            )

        token = generate_session_token()
        await run_in_threadpool(
            store.create_session,
            app_settings,
            token,
            identity["user_id"],
            identity["workspace_id"],
        )
        response.set_cookie(
            key=app_settings.cookie_name,
            value=token,
            httponly=True,
            secure=app_settings.secure_cookies,
            samesite="lax",
            max_age=app_settings.session_ttl_hours * 3600,
            path="/",
        )
        await run_in_threadpool(
            store.record_audit,
            app_settings,
            identity["workspace_id"],
            identity["user_id"],
            "auth.login",
            "session",
        )
        return {"username": identity["username"]}

    @application.post("/api/v1/auth/change-password", tags=["Authentication"])
    async def change_password(
        payload: PasswordChangeRequest,
        request: Request,
        identity: Authenticated,
    ) -> dict[str, bool]:
        if identity.get("api_key_id"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="API keys cannot change account passwords.",
            )
        token = request.cookies.get(app_settings.cookie_name)
        if not token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Sign in again before changing your password.",
            )
        changed = await run_in_threadpool(
            store.change_password,
            app_settings,
            identity["user_id"],
            token,
            payload.current_password,
            payload.new_password,
        )
        if not changed:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The current password is incorrect.",
            )
        await audit(identity, "auth.password_changed", "user", identity["user_id"])
        return {"success": True}


    @application.post("/api/v1/auth/logout", tags=["Authentication"])
    async def logout(request: Request, response: Response) -> dict[str, bool]:
        token = request.cookies.get(app_settings.cookie_name)
        if token:
            await run_in_threadpool(store.delete_session, app_settings, token)
        response.delete_cookie(
            key=app_settings.cookie_name,
            path="/",
            httponly=True,
            secure=app_settings.secure_cookies,
            samesite="lax",
        )
        return {"success": True}

    @application.get("/api/v1/auth/me", tags=["Authentication"])
    async def me(identity: Authenticated) -> dict:
        workspaces = await run_in_threadpool(
            store.list_workspaces,
            app_settings,
            identity["user_id"],
        )
        return {**identity, "workspaces": workspaces}

    @application.get("/api/v1/workspaces", tags=["Workspaces"])
    async def list_user_workspaces(identity: Authenticated) -> list[dict]:
        return await run_in_threadpool(
            store.list_workspaces,
            app_settings,
            identity["user_id"],
        )

    @application.post("/api/v1/workspaces", status_code=201, tags=["Workspaces"])
    async def create_workspace(
        payload: WorkspaceCreate,
        request: Request,
        response: Response,
        identity: Authenticated,
    ) -> dict:
        if identity.get("api_key_id"):
            raise HTTPException(403, "API keys cannot create workspaces.")
        workspace = await run_in_threadpool(
            store.create_workspace,
            app_settings,
            identity["user_id"],
            payload.name,
        )
        token = request.cookies.get(app_settings.cookie_name)
        if token:
            await run_in_threadpool(
                store.switch_session_workspace,
                app_settings,
                token,
                workspace["id"],
            )
        await audit(identity, "workspace.created", "workspace", workspace["id"])
        return workspace

    @application.post("/api/v1/workspaces/{workspace_id}/switch", tags=["Workspaces"])
    async def switch_workspace(
        workspace_id: str,
        request: Request,
        identity: Authenticated,
    ) -> dict:
        if identity.get("api_key_id"):
            raise HTTPException(403, "API keys cannot switch workspaces.")
        token = request.cookies.get(app_settings.cookie_name)
        workspace = (
            await run_in_threadpool(
                store.switch_session_workspace,
                app_settings,
                token,
                workspace_id,
            )
            if token
            else None
        )
        if workspace is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workspace not found or you are not a member.",
            )
        return workspace

    @application.get("/api/v1/overview", tags=["Dashboard"])
    async def get_overview(identity: Authenticated) -> dict:
        require_scope(identity, "extractions:read")
        return await run_in_threadpool(
            store.overview,
            app_settings,
            identity["workspace_id"],
        )

    @application.get("/api/v1/sources", tags=["Sources"])
    async def get_sources(identity: Authenticated) -> list[dict]:
        require_scope(identity, "sources:read")
        return await run_in_threadpool(
            store.list_sources,
            app_settings,
            identity["workspace_id"],
        )

    @application.post(
        "/api/v1/sources",
        status_code=status.HTTP_201_CREATED,
        tags=["Sources"],
    )
    async def add_source(payload: SourceCreate, identity: Administrator) -> dict:
        hostname, _addresses = await run_in_threadpool(validate_new_source, payload.hostname)
        try:
            source = await run_in_threadpool(
                store.create_source,
                app_settings,
                identity["workspace_id"],
                payload.name,
                hostname,
            )
        except IntegrityError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This hostname is already registered in this workspace.",
            ) from exc
        await audit(identity, "source.created", "source", source["id"], {"hostname": hostname})
        return source

    @application.patch("/api/v1/sources/{source_id}", tags=["Sources"])
    async def set_source_enabled(
        source_id: str,
        identity: Administrator,
        enabled: bool = Query(...),
    ) -> dict[str, bool]:
        updated = await run_in_threadpool(
            store.update_source_enabled,
            app_settings,
            identity["workspace_id"],
            source_id,
            enabled,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Source not found.")
        await audit(
            identity,
            "source.enabled" if enabled else "source.disabled",
            "source",
            source_id,
        )
        return {"success": True}

    @application.delete("/api/v1/sources/{source_id}", tags=["Sources"])
    async def disable_source(source_id: str, identity: Administrator) -> dict[str, bool]:
        updated = await run_in_threadpool(
            store.delete_source,
            app_settings,
            identity["workspace_id"],
            source_id,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Source not found.")
        await audit(identity, "source.disabled", "source", source_id)
        return {"success": True}

    @application.post(
        "/api/v1/extractions",
        status_code=status.HTTP_201_CREATED,
        tags=["Extractions"],
    )
    async def create_extraction(
        payload: ExtractionRequest,
        request: Request,
        response: Response,
        identity: Authenticated,
    ) -> dict:
        require_scope(identity, "extractions:create")
        source_url = str(payload.url)
        try:
            hostname = normalize_hostname(urllib.parse.urlsplit(source_url).hostname or "")
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Invalid source hostname.",
            ) from exc

        source = await run_in_threadpool(
            store.get_enabled_source,
            app_settings,
            identity["workspace_id"],
            hostname,
        )
        if source is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Add and enable this hostname in Sources before extracting from it.",
            )

        retry_after = await run_in_threadpool(
            store.consume_extraction_quota,
            app_settings,
            identity["workspace_id"],
            app_settings.max_extractions_per_minute,
        )
        if retry_after > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="The workspace extraction request limit has been reached.",
                headers={"Retry-After": str(retry_after)},
            )

        queue = request.app.state.queue
        queued = queue.durable
        if queued:
            encrypted_payload = encrypt_queue_payload(
                app_settings,
                json.dumps(
                    {"source_url": source_url, "hostname": hostname},
                    separators=(",", ":"),
                ),
            )
            run = await run_in_threadpool(
                store.create_queued_run,
                app_settings,
                identity["workspace_id"],
                source["id"],
                sanitize_url(source_url),
                identity.get("user_id"),
                encrypted_payload,
            )
        else:
            run = await run_in_threadpool(
                store.create_run,
                app_settings,
                identity["workspace_id"],
                source["id"],
                sanitize_url(source_url),
                identity.get("user_id"),
                status="running",
            )

        await audit(
            identity,
            "extraction.queued" if queued else "extraction.started",
            "extraction",
            run["id"],
            {"hostname": hostname, "queue": queue.name},
        )

        if queued:
            response.status_code = status.HTTP_202_ACCEPTED
            return await run_in_threadpool(
                store.get_run,
                app_settings,
                identity["workspace_id"],
                run["id"],
            )

        started = time.perf_counter()
        try:
            async with request.app.state.extraction_semaphore:
                result = await collect(source_url, source["hostname"], app_settings)
            duration_ms = round((time.perf_counter() - started) * 1000)
            await run_in_threadpool(
                store.finish_run,
                app_settings,
                run["id"],
                identity["workspace_id"],
                status="succeeded",
                duration_ms=duration_ms,
                result=result,
            )
            await audit(identity, "extraction.completed", "extraction", run["id"])
        except HTTPException as exc:
            duration_ms = round((time.perf_counter() - started) * 1000)
            await run_in_threadpool(
                store.finish_run,
                app_settings,
                run["id"],
                identity["workspace_id"],
                status="failed",
                duration_ms=duration_ms,
                error=str(exc.detail),
            )
            await audit(identity, "extraction.failed", "extraction", run["id"])
            raise
        except asyncio.CancelledError:
            duration_ms = round((time.perf_counter() - started) * 1000)
            await run_in_threadpool(
                store.finish_run,
                app_settings,
                run["id"],
                identity["workspace_id"],
                status="failed",
                duration_ms=duration_ms,
                error="The extraction request was cancelled.",
            )
            raise
        except Exception as exc:
            logger.exception("Unexpected extraction failure for run %s", run["id"])
            duration_ms = round((time.perf_counter() - started) * 1000)
            await run_in_threadpool(
                store.finish_run,
                app_settings,
                run["id"],
                identity["workspace_id"],
                status="failed",
                duration_ms=duration_ms,
                error="An unexpected extraction error occurred.",
            )
            await audit(identity, "extraction.failed", "extraction", run["id"])
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="An unexpected extraction error occurred.",
            ) from exc

        return await run_in_threadpool(
            store.get_run,
            app_settings,
            identity["workspace_id"],
            run["id"],
        )

    @application.get("/api/v1/extractions", tags=["Extractions"])
    async def get_extractions(
        identity: Authenticated,
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        run_status: str | None = Query(default=None, alias="status"),
        query: str | None = Query(default=None, max_length=200),
    ) -> dict:
        require_scope(identity, "extractions:read")
        if run_status not in {None, "queued", "running", "succeeded", "failed"}:
            raise HTTPException(status_code=422, detail="Invalid status filter.")
        items, total = await run_in_threadpool(
            store.list_runs,
            app_settings,
            identity["workspace_id"],
            limit=limit,
            offset=offset,
            status=run_status,
            query=query.strip() if query else None,
        )
        return {"items": items, "total": total, "limit": limit, "offset": offset}

    @application.get("/api/v1/extractions/{run_id}", tags=["Extractions"])
    async def get_extraction(run_id: str, identity: Authenticated) -> dict:
        require_scope(identity, "extractions:read")
        run = await run_in_threadpool(
            store.get_run,
            app_settings,
            identity["workspace_id"],
            run_id,
        )
        if run is None:
            raise HTTPException(status_code=404, detail="Extraction not found.")
        return run

    @application.delete("/api/v1/extractions/{run_id}", tags=["Extractions"])
    async def remove_extraction(run_id: str, identity: Administrator) -> dict[str, bool]:
        try:
            removed = await run_in_threadpool(
                store.delete_run,
                app_settings,
                identity["workspace_id"],
                run_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if not removed:
            raise HTTPException(status_code=404, detail="Extraction not found.")
        await audit(identity, "extraction.deleted", "extraction", run_id)
        return {"success": True}

    @application.get("/api/v1/members", tags=["Workspace members"])
    async def get_members(identity: Administrator) -> list[dict]:
        return await run_in_threadpool(
            store.list_members,
            app_settings,
            identity["workspace_id"],
        )

    @application.post("/api/v1/members", status_code=201, tags=["Workspace members"])
    async def create_member(payload: MemberCreate, identity: Administrator) -> dict:
        try:
            member = await run_in_threadpool(
                store.add_member,
                app_settings,
                identity["workspace_id"],
                username=payload.username,
                display_name=payload.display_name,
                password=payload.password,
                email=str(payload.email) if payload.email else None,
                role=payload.role,
            )
        except IntegrityError as exc:
            raise HTTPException(409, "The username or email is already in use.") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        await audit(identity, "member.added", "user", member["id"], {"role": payload.role})
        return member

    @application.patch("/api/v1/members/{membership_id}", tags=["Workspace members"])
    async def update_member(
        membership_id: str,
        payload: MemberRoleUpdate,
        identity: Administrator,
    ) -> dict[str, bool]:
        if identity["role"] != "owner" and payload.role == "owner":
            raise HTTPException(403, "Only a workspace owner can assign the owner role.")
        try:
            updated = await run_in_threadpool(
                store.update_member_role,
                app_settings,
                identity["workspace_id"],
                membership_id,
                payload.role,
                actor_role=identity["role"],
            )
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if not updated:
            raise HTTPException(404, "Workspace member not found.")
        await audit(identity, "member.role_changed", "membership", membership_id)
        return {"success": True}

    @application.delete("/api/v1/members/{membership_id}", tags=["Workspace members"])
    async def delete_member(membership_id: str, identity: Administrator) -> dict[str, bool]:
        try:
            removed = await run_in_threadpool(
                store.remove_member,
                app_settings,
                identity["workspace_id"],
                membership_id,
                actor_role=identity["role"],
            )
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if not removed:
            raise HTTPException(404, "Workspace member not found.")
        await audit(identity, "member.removed", "membership", membership_id)
        return {"success": True}

    @application.get("/api/v1/api-keys", tags=["API keys"])
    async def get_api_keys(identity: Administrator) -> list[dict]:
        return await run_in_threadpool(
            store.list_api_keys,
            app_settings,
            identity["workspace_id"],
        )

    @application.post("/api/v1/api-keys", status_code=201, tags=["API keys"])
    async def add_api_key(payload: ApiKeyCreate, identity: Administrator) -> dict:
        expires_at = (
            timestamp(utc_now() + timedelta(days=payload.expires_in_days))
            if payload.expires_in_days
            else None
        )
        key = await run_in_threadpool(
            store.create_api_key,
            app_settings,
            identity["workspace_id"],
            identity["user_id"],
            payload.name,
            payload.scopes,
            expires_at,
        )
        await audit(identity, "api_key.created", "api_key", key["id"], {"scopes": key["scopes"]})
        return key

    @application.delete("/api/v1/api-keys/{key_id}", tags=["API keys"])
    async def remove_api_key(key_id: str, identity: Administrator) -> dict[str, bool]:
        revoked = await run_in_threadpool(
            store.revoke_api_key,
            app_settings,
            identity["workspace_id"],
            key_id,
        )
        if not revoked:
            raise HTTPException(404, "API key not found.")
        await audit(identity, "api_key.revoked", "api_key", key_id)
        return {"success": True}

    @application.get("/api/v1/audit", tags=["Audit"])
    async def get_audit(
        identity: Administrator,
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
    ) -> dict:
        items, total = await run_in_threadpool(
            store.list_audit_events,
            app_settings,
            identity["workspace_id"],
            limit=limit,
            offset=offset,
        )
        return {"items": items, "total": total, "limit": limit, "offset": offset}

    @application.get("/api/v1/settings", tags=["Settings"])
    async def get_settings_view(identity: Authenticated) -> dict:
        return store.runtime_settings(app_settings)

    return application


app = create_app()
