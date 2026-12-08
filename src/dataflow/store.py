import json
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.orm import Session as OrmSession

from dataflow.config import Settings
from dataflow.database import get_database
from dataflow.models import (
    ApiKey,
    AuditEvent,
    ExtractionRun,
    LoginAttempt,
    Membership,
    Session,
    Source,
    User,
    Workspace,
)
from dataflow.security import (
    DUMMY_PASSWORD_HASH,
    hash_password,
    hash_token,
    login_identity_key,
    normalize_hostname,
    parse_timestamp,
    timestamp,
    utc_now,
    verify_password,
)


@contextmanager
def db_session(settings: Settings) -> Iterator[OrmSession]:
    session: OrmSession = get_database(settings).session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _user_view(user: User, membership: Membership) -> dict[str, Any]:
    return {
        "id": user.id,
        "membership_id": membership.id,
        "username": user.username,
        "email": user.email,
        "display_name": user.display_name,
        "is_active": user.is_active,
        "role": membership.role,
        "created_at": user.created_at,
    }


def _workspace_view(workspace: Workspace, membership: Membership) -> dict[str, Any]:
    return {
        "id": workspace.id,
        "name": workspace.name,
        "role": membership.role,
        "created_at": workspace.created_at,
    }


def _run_schema_migrations(settings: Settings) -> None:
    project_root = Path.cwd()
    if not (project_root / "alembic.ini").is_file():
        project_root = Path(__file__).resolve().parents[2]
    config = Config(str(project_root / "alembic.ini"))
    config.set_main_option("script_location", str(project_root / "migrations"))
    config.set_main_option(
        "sqlalchemy.url",
        settings.resolved_database_url.replace("%", "%%"),
    )
    config.attributes["dataflow_settings"] = settings
    command.upgrade(config, "head")


def initialize(settings: Settings) -> None:
    _run_schema_migrations(settings)
    now = timestamp()

    with db_session(settings) as session:
        workspace = session.scalar(
            select(Workspace).order_by(Workspace.created_at).limit(1)
        )
        if workspace is None:
            workspace = Workspace(
                id=str(uuid4()),
                name=settings.workspace_name,
                created_at=now,
            )
            session.add(workspace)
            session.flush()

        admin = session.scalar(
            select(User).where(User.username == settings.dashboard_username)
        )
        if admin is None:
            if settings.is_production and len(settings.dashboard_password) < 24:
                raise RuntimeError(
                    "Production bootstrap password must contain at least 24 characters."
                )
            if not settings.dashboard_password:
                raise RuntimeError(
                    "Set DATAFLOW_DASHBOARD_PASSWORD before starting DataFlow. "
                    "It is used only to bootstrap the first workspace owner."
                )
            admin = User(
                id=str(uuid4()),
                username=settings.dashboard_username,
                email=None,
                display_name=settings.dashboard_username,
                password_hash=hash_password(settings.dashboard_password),
                is_active=True,
                is_platform_admin=False,
                created_at=now,
                updated_at=now,
            )
            session.add(admin)
            session.flush()

        membership = session.scalar(
            select(Membership).where(
                Membership.workspace_id == workspace.id,
                Membership.user_id == admin.id,
            )
        )
        if membership is None:
            session.add(
                Membership(
                    id=str(uuid4()),
                    workspace_id=workspace.id,
                    user_id=admin.id,
                    role="owner",
                    created_at=now,
                )
            )

        for hostname in settings.allowed_hosts:
            try:
                host = normalize_hostname(hostname)
            except ValueError as exc:
                raise RuntimeError(
                    f"DATAFLOW_ALLOWED_HOSTS contains an invalid hostname: {hostname!r}"
                ) from exc
            exists = session.scalar(
                select(Source.id).where(
                    Source.workspace_id == workspace.id,
                    Source.hostname == host,
                )
            )
            if exists is None:
                session.add(
                    Source(
                        id=str(uuid4()),
                        workspace_id=workspace.id,
                        name=host,
                        hostname=host,
                        enabled=True,
                        created_at=now,
                    )
                )

def health_check(settings: Settings) -> None:
    get_database(settings).check()


def get_bootstrap_workspace(settings: Settings) -> dict[str, Any]:
    with db_session(settings) as session:
        workspace = session.scalar(select(Workspace).order_by(Workspace.created_at).limit(1))
        if workspace is None:
            raise RuntimeError("The initial workspace has not been created.")
        return {"id": workspace.id, "name": workspace.name}


def authenticate_password(
    settings: Settings,
    username: str,
    password: str,
    remote_ip: str | None,
) -> dict[str, Any] | None:
    identity = login_identity_key(username, remote_ip)
    now = utc_now()
    with db_session(settings) as session:
        attempt = session.get(LoginAttempt, identity)
        if attempt and attempt.blocked_until:
            if parse_timestamp(attempt.blocked_until) > now:
                return None

        user = session.scalar(
            select(User).where(func.lower(User.username) == username.strip().lower())
        )
        password_hash = (
            user.password_hash
            if user is not None and user.is_active
            else DUMMY_PASSWORD_HASH
        )
        password_valid = verify_password(password, password_hash)
        authenticated = bool(user and user.is_active and password_valid)

        if not authenticated:
            if attempt is None:
                attempt = LoginAttempt(
                    username=identity,
                    failed_count=0,
                    window_started_at=timestamp(now),
                    blocked_until=None,
                )
                session.add(attempt)
                session.flush()

            window_started = parse_timestamp(attempt.window_started_at)
            if now - window_started >= timedelta(minutes=settings.login_window_minutes):
                attempt.failed_count = 1
                attempt.window_started_at = timestamp(now)
            else:
                attempt.failed_count += 1

            attempt.blocked_until = (
                timestamp(now + timedelta(minutes=settings.login_block_minutes))
                if attempt.failed_count >= settings.login_max_attempts
                else None
            )
            return None

        if attempt is not None:
            session.delete(attempt)

        memberships = session.execute(
            select(Membership, Workspace)
            .join(Workspace, Workspace.id == Membership.workspace_id)
            .where(Membership.user_id == user.id)
            .order_by(Membership.created_at)
        ).all()
        if not memberships:
            return None

        membership, workspace = memberships[0]
        return {
            "user_id": user.id,
            "username": user.username,
            "display_name": user.display_name,
            "role": membership.role,
            "workspace_id": workspace.id,
            "workspace_name": workspace.name,
        }


def login_retry_after(
    settings: Settings,
    username: str,
    remote_ip: str | None,
) -> int:
    identity = login_identity_key(username, remote_ip)
    with db_session(settings) as session:
        attempt = session.get(LoginAttempt, identity)
        if attempt is None or attempt.blocked_until is None:
            return 0
        return max(
            0,
            int((parse_timestamp(attempt.blocked_until) - utc_now()).total_seconds()),
        )


def create_session(
    settings: Settings,
    token: str,
    user_id: str,
    workspace_id: str,
) -> str:
    now = utc_now()
    expires_at = timestamp(now + timedelta(hours=settings.session_ttl_hours))
    with db_session(settings) as session:
        user = session.get(User, user_id)
        if user is None:
            raise ValueError("Cannot create a session for an unknown user.")
        session.add(
            Session(
                token_hash=hash_token(token),
                username=user.username,
                user_id=user_id,
                workspace_id=workspace_id,
                expires_at=expires_at,
                created_at=timestamp(now),
            )
        )
    return expires_at


def get_session(settings: Settings, token: str) -> dict[str, Any] | None:
    with db_session(settings) as session:
        stored = session.get(Session, hash_token(token))
        if stored is None or parse_timestamp(stored.expires_at) <= utc_now():
            if stored is not None:
                session.delete(stored)
            return None

        if not stored.user_id or not stored.workspace_id:
            session.delete(stored)
            return None

        user = session.get(User, stored.user_id)
        membership = session.scalar(
            select(Membership).where(
                Membership.user_id == stored.user_id,
                Membership.workspace_id == stored.workspace_id,
            )
        )
        workspace = session.get(Workspace, stored.workspace_id)
        if user is None or not user.is_active or membership is None or workspace is None:
            session.delete(stored)
            return None

        return {
            "user_id": user.id,
            "username": user.username,
            "email": user.email,
            "display_name": user.display_name,
            "role": membership.role,
            "workspace_id": workspace.id,
            "workspace_name": workspace.name,
            "expires_at": stored.expires_at,
        }


def delete_session(settings: Settings, token: str) -> None:
    with db_session(settings) as session:
        stored = session.get(Session, hash_token(token))
        if stored is not None:
            session.delete(stored)


def list_workspaces(settings: Settings, user_id: str) -> list[dict[str, Any]]:
    with db_session(settings) as session:
        results = session.execute(
            select(Workspace, Membership)
            .join(Membership, Membership.workspace_id == Workspace.id)
            .where(Membership.user_id == user_id)
            .order_by(Workspace.name)
        ).all()
        return [_workspace_view(workspace, membership) for workspace, membership in results]


def switch_session_workspace(
    settings: Settings,
    token: str,
    workspace_id: str,
) -> dict[str, Any] | None:
    with db_session(settings) as session:
        stored = session.get(Session, hash_token(token))
        if stored is None or stored.user_id is None:
            return None
        membership = session.scalar(
            select(Membership).where(
                Membership.user_id == stored.user_id,
                Membership.workspace_id == workspace_id,
            )
        )
        workspace = session.get(Workspace, workspace_id)
        if membership is None or workspace is None:
            return None
        stored.workspace_id = workspace_id
        return {"id": workspace.id, "name": workspace.name, "role": membership.role}


def create_workspace(
    settings: Settings,
    user_id: str,
    name: str,
) -> dict[str, Any]:
    now = timestamp()
    workspace = Workspace(id=str(uuid4()), name=name.strip(), created_at=now)
    membership = Membership(
        id=str(uuid4()),
        workspace_id=workspace.id,
        user_id=user_id,
        role="owner",
        created_at=now,
    )
    with db_session(settings) as session:
        session.add(workspace)
        session.add(membership)
    return _workspace_view(workspace, membership)


def list_members(settings: Settings, workspace_id: str) -> list[dict[str, Any]]:
    with db_session(settings) as session:
        rows = session.execute(
            select(User, Membership)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.workspace_id == workspace_id)
            .order_by(User.username)
        ).all()
        return [_user_view(user, membership) for user, membership in rows]


def add_member(
    settings: Settings,
    workspace_id: str,
    *,
    username: str,
    display_name: str,
    password: str,
    email: str | None,
    role: str,
) -> dict[str, Any]:
    now = timestamp()
    with db_session(settings) as session:
        workspace = session.get(Workspace, workspace_id)
        if workspace is None:
            raise ValueError("Workspace not found.")
        user = session.scalar(
            select(User).where(func.lower(User.username) == username.strip().lower())
        )
        if user is None:
            user = User(
                id=str(uuid4()),
                username=username.strip(),
                email=email.strip().lower() if email else None,
                display_name=display_name.strip(),
                password_hash=hash_password(password),
                is_active=True,
                is_platform_admin=False,
                created_at=now,
                updated_at=now,
            )
            session.add(user)
            session.flush()
        membership = session.scalar(
            select(Membership).where(
                Membership.workspace_id == workspace_id,
                Membership.user_id == user.id,
            )
        )
        if membership is not None:
            raise ValueError("This user is already a member of the workspace.")
        membership = Membership(
            id=str(uuid4()),
            workspace_id=workspace_id,
            user_id=user.id,
            role=role,
            created_at=now,
        )
        session.add(membership)
        session.flush()
        return _user_view(user, membership)


def update_member_role(
    settings: Settings,
    workspace_id: str,
    membership_id: str,
    role: str,
) -> bool:
    with db_session(settings) as session:
        membership = session.scalar(
            select(Membership).where(
                Membership.id == membership_id,
                Membership.workspace_id == workspace_id,
            )
        )
        if membership is None:
            return False
        if membership.role == "owner" and role != "owner":
            owner_count = session.scalar(
                select(func.count()).select_from(Membership).where(
                    Membership.workspace_id == workspace_id,
                    Membership.role == "owner",
                )
            ) or 0
            if owner_count <= 1:
                raise ValueError("A workspace must retain at least one owner.")
        membership.role = role
        return True
mport json
import secrets
from contextlib import contextmanager
from datetime import timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import case, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as OrmSession

from dataflow.config import Settings
from dataflow.database import get_database
from dataflow.models import (
    ApiKey,
    AuditEvent,
    Base,
    ExtractionRun,
    LoginAttempt,
    Membership,
    Session,
    Source,
    User,
    Workspace,
)
from dataflow.security import (
    generate_session_token,
    hash_password,
    hash_token,
    login_identity_key,
    normalize_hostname,
    parse_timestamp,
    timestamp,
    utc_now,
    verify_password,
)


@contextmanager
def db_session(settings: Settings):
    session: OrmSession = get_database(settings).session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _user_view(user: User, membership: Membership) -> dict[str, Any]:
    return {
        "id": user.id,
        "membership_id": membership.id,
        "username": user.username,
        "email": user.email,
        "display_name": user.display_name,
        "is_active": user.is_active,
        "role": membership.role,
        "created_at": user.created_at,
    }


def _workspace_view(workspace: Workspace, membership: Membership) -> dict[str, Any]:
    return {
        "id": workspace.id,
        "name": workspace.name,
        "role": membership.role,
        "created_at": workspace.created_at,
    }


def _run_schema_migrations(settings: Settings) -> None:
    project_root = __import__("pathlib").Path.cwd()
    if not (project_root / "alembic.ini").is_file():
        project_root = __import__("pathlib").Path(__file__).resolve().parents[2]
    config = __import__("alembic.config", fromlist=["Config"]).Config(
        str(project_root / "alembic.ini")
    )
    config.set_main_option("script_location", str(project_root / "migrations"))
    config.set_main_option(
        "sqlalchemy.url",
        settings.resolved_database_url.replace("%", "%%"),
    )
    config.attributes["dataflow_settings"] = settings
    __import__("alembic.command", fromlist=["upgrade"]).upgrade(config, "head")


def initialize(settings: Settings) -> None:
    _run_schema_migrations(settings)
    now = timestamp()

    with db_session(settings) as session:
        workspace = session.scalar(
            select(Workspace).order_by(Workspace.created_at).limit(1)
        )
        if workspace is None:
            workspace = Workspace(
                id=str(uuid4()),
                name=settings.workspace_name,
                created_at=now,
            )
            session.add(workspace)
            session.flush()

        admin = session.scalar(
            select(User).where(User.username == settings.dashboard_username)
        )
        if admin is None:
            if not settings.dashboard_password:
                raise RuntimeError(
                    "Set DATAFLOW_DASHBOARD_PASSWORD before starting DataFlow. "
                    "It is used only to bootstrap the first workspace owner."
                )
            admin = User(
                id=str(uuid4()),
                username=settings.dashboard_username,
                email=None,
                display_name=settings.dashboard_username,
                password_hash=hash_password(settings.dashboard_password),
                is_active=True,
                is_platform_admin=False,
                created_at=now,
                updated_at=now,
            )
            session.add(admin)
            session.flush()

        membership = session.scalar(
            select(Membership).where(
                Membership.workspace_id == workspace.id,
                Membership.user_id == admin.id,
            )
        )
        if membership is None:
            session.add(
                Membership(
                    id=str(uuid4()),
                    workspace_id=workspace.id,
                    user_id=admin.id,
                    role="owner",
                    created_at=now,
                )
            )

        for hostname in settings.allowed_hosts:
            try:
                host = normalize_hostname(hostname)
            except ValueError as exc:
                raise RuntimeError(
                    f"DATAFLOW_ALLOWED_HOSTS contains an invalid hostname: {hostname!r}"
                ) from exc
            exists = session.scalar(
                select(Source.id).where(
                    Source.workspace_id == workspace.id,
                    Source.hostname == host,
                )
            )
            if exists is None:
                session.add(
                    Source(
                        id=str(uuid4()),
                        workspace_id=workspace.id,
                        name=host,
                        hostname=host,
                        enabled=True,
                        created_at=now,
                    )
                )

def health_check(settings: Settings) -> None:
    get_database(settings).check()


def get_bootstrap_workspace(settings: Settings) -> dict[str, Any]:
    with db_session(settings) as session:
        workspace = session.scalar(select(Workspace).order_by(Workspace.created_at).limit(1))
        if workspace is None:
            raise RuntimeError("The initial workspace has not been created.")
        return {"id": workspace.id, "name": workspace.name}


def authenticate_password(
    settings: Settings,
    username: str,
    password: str,
    remote_ip: str | None,
) -> dict[str, Any] | None:
    identity = login_identity_key(username, remote_ip)
    now = utc_now()
    with db_session(settings) as session:
        attempt = session.get(LoginAttempt, identity)
        if attempt and attempt.blocked_until:
            if parse_timestamp(attempt.blocked_until) > now:
                return None

        user = session.scalar(
            select(User).where(func.lower(User.username) == username.strip().lower())
        )
        authenticated = bool(
            user
            and user.is_active
            and verify_password(password, user.password_hash)
        )

        if not authenticated:
            if attempt is None:
                attempt = LoginAttempt(
                    username=identity,
                    failed_count=0,
                    window_started_at=timestamp(now),
                    blocked_until=None,
                )
                session.add(attempt)
                session.flush()

            window_started = parse_timestamp(attempt.window_started_at)
            if now - window_started >= timedelta(minutes=settings.login_window_minutes):
                attempt.failed_count = 1
                attempt.window_started_at = timestamp(now)
            else:
                attempt.failed_count += 1

            attempt.blocked_until = (
                timestamp(now + timedelta(minutes=settings.login_block_minutes))
                if attempt.failed_count >= settings.login_max_attempts
                else None
            )
            return None

        if attempt is not None:
            session.delete(attempt)

        memberships = session.execute(
            select(Membership, Workspace)
            .join(Workspace, Workspace.id == Membership.workspace_id)
            .where(Membership.user_id == user.id)
            .order_by(Membership.created_at)
        ).all()
        if not memberships:
            return None

        membership, workspace = memberships[0]
        return {
            "user_id": user.id,
            "username": user.username,
            "display_name": user.display_name,
            "role": membership.role,
            "workspace_id": workspace.id,
            "workspace_name": workspace.name,
        }


def login_retry_after(
    settings: Settings,
    username: str,
    remote_ip: str | None,
) -> int:
    identity = login_identity_key(username, remote_ip)
    with db_session(settings) as session:
        attempt = session.get(LoginAttempt, identity)
        if attempt is None or attempt.blocked_until is None:
            return 0
        return max(
            0,
            int((parse_timestamp(attempt.blocked_until) - utc_now()).total_seconds()),
        )


def create_session(
    settings: Settings,
    token: str,
    user_id: str,
    workspace_id: str,
) -> str:
    now = utc_now()
    expires_at = timestamp(now + timedelta(hours=settings.session_ttl_hours))
    with db_session(settings) as session:
        user = session.get(User, user_id)
        if user is None:
            raise ValueError("Cannot create a session for an unknown user.")
        session.add(
            Session(
                token_hash=hash_token(token),
                username=user.username,
                user_id=user_id,
                workspace_id=workspace_id,
                expires_at=expires_at,
                created_at=timestamp(now),
            )
        )
    return expires_at


def get_session(settings: Settings, token: str) -> dict[str, Any] | None:
    now = timestamp()
    with db_session(settings) as session:
        stored = session.get(Session, hash_token(token))
        if stored is None or parse_timestamp(stored.expires_at) <= utc_now():
            if stored is not None:
                session.delete(stored)
            return None

        if not stored.user_id or not stored.workspace_id:
            session.delete(stored)
            return None

        user = session.get(User, stored.user_id)
        membership = session.scalar(
            select(Membership).where(
                Membership.user_id == stored.user_id,
                Membership.workspace_id == stored.workspace_id,
            )
        )
        workspace = session.get(Workspace, stored.workspace_id)
        if user is None or not user.is_active or membership is None or workspace is None:
            session.delete(stored)
            return None

        return {
            "user_id": user.id,
            "username": user.username,
            "email": user.email,
            "display_name": user.display_name,
            "role": membership.role,
            "workspace_id": workspace.id,
            "workspace_name": workspace.name,
            "expires_at": stored.expires_at,
        }


def delete_session(settings: Settings, token: str) -> None:
    with db_session(settings) as session:
        stored = session.get(Session, hash_token(token))
        if stored is not None:
            session.delete(stored)


def list_workspaces(settings: Settings, user_id: str) -> list[dict[str, Any]]:
    with db_session(settings) as session:
        results = session.execute(
            select(Workspace, Membership)
            .join(Membership, Membership.workspace_id == Workspace.id)
            .where(Membership.user_id == user_id)
            .order_by(Workspace.name)
        ).all()
        return [_workspace_view(workspace, membership) for workspace, membership in results]


def switch_session_workspace(
    settings: Settings,
    token: str,
    workspace_id: str,
) -> dict[str, Any] | None:
    with db_session(settings) as session:
        stored = session.get(Session, hash_token(token))
        if stored is None or stored.user_id is None:
            return None
        membership = session.scalar(
            select(Membership).where(
                Membership.user_id == stored.user_id,
                Membership.workspace_id == workspace_id,
            )
        )
        workspace = session.get(Workspace, workspace_id)
        if membership is None or workspace is None:
            return None
        stored.workspace_id = workspace_id
        return {"id": workspace.id, "name": workspace.name, "role": membership.role}


def create_workspace(
    settings: Settings,
    user_id: str,
    name: str,
) -> dict[str, Any]:
    now = timestamp()
    workspace = Workspace(id=str(uuid4()), name=name.strip(), created_at=now)
    membership = Membership(
        id=str(uuid4()),
        workspace_id=workspace.id,
        user_id=user_id,
        role="owner",
        created_at=now,
    )
    with db_session(settings) as session:
        session.add(workspace)
        session.add(membership)
    return _workspace_view(workspace, membership)


def list_members(settings: Settings, workspace_id: str) -> list[dict[str, Any]]:
    with db_session(settings) as session:
        rows = session.execute(
            select(User, Membership)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.workspace_id == workspace_id)
            .order_by(User.username)
        ).all()
        return [_user_view(user, membership) for user, membership in rows]


def add_member(
    settings: Settings,
    workspace_id: str,
    *,
    username: str,
    display_name: str,
    password: str,
    email: str | None,
    role: str,
) -> dict[str, Any]:
    now = timestamp()
    with db_session(settings) as session:
        workspace = session.get(Workspace, workspace_id)
        if workspace is None:
            raise ValueError("Workspace not found.")
        user = session.scalar(
            select(User).where(func.lower(User.username) == username.strip().lower())
        )
        if user is None:
            user = User(
                id=str(uuid4()),
                username=username.strip(),
                email=email.strip().lower() if email else None,
                display_name=display_name.strip(),
                password_hash=hash_password(password),
                is_active=True,
                is_platform_admin=False,
                created_at=now,
                updated_at=now,
            )
            session.add(user)
            session.flush()
        membership = session.scalar(
            select(Membership).where(
                Membership.workspace_id == workspace_id,
                Membership.user_id == user.id,
            )
        )
        if membership is not None:
            raise ValueError("This user is already a member of the workspace.")
        membership = Membership(
            id=str(uuid4()),
            workspace_id=workspace_id,
            user_id=user.id,
            role=role,
            created_at=now,
        )
        session.add(membership)
        session.flush()
        return _user_view(user, membership)


def update_member_role(
    settings: Settings,
    workspace_id: str,
    membership_id: str,
    role: str,
) -> bool:
    with db_session(settings) as session:
        membership = session.scalar(
            select(Membership).where(
                Membership.id == membership_id,
                Membership.workspace_id == workspace_id,
            )
        )
        if membership is None:
            return False
        membership.role = role
        return True


def remove_member(
    settings: Settings,
    workspace_id: str,
    membership_id: str,
) -> bool:
    with db_session(settings) as session:
        membership = session.scalar(
            select(Membership).where(
                Membership.id == membership_id,
                Membership.workspace_id == workspace_id,
            )
        )
        if membership is None:
            return False
        if membership.role == "owner":
            owners = session.scalar(
                select(func.count()).select_from(Membership).where(
                    Membership.workspace_id == workspace_id,
                    Membership.role == "owner",
                )
            )
            if owners <= 1:
                raise ValueError("A workspace must retain at least one owner.")
        session.execute(
            update(Session)
            .where(
                Session.user_id == membership.user_id,
                Session.workspace_id == workspace_id,
            )
            .values(expires_at="1970-01-01T00:00:00+00:00")
        )
        session.delete(membership)
        return True


def list_sources(settings: Settings, workspace_id: str) -> list[dict[str, Any]]:
    with db_session(settings) as session:
        sources = session.scalars(
            select(Source)
            .where(Source.workspace_id == workspace_id)
            .order_by(func.lower(Source.name))
        ).all()
        return [
            {
                "id": source.id,
                "name": source.name,
                "hostname": source.hostname,
                "enabled": source.enabled,
                "created_at": source.created_at,
            }
            for source in sources
        ]


def get_enabled_source(
    settings: Settings,
    workspace_id: str,
    hostname: str,
) -> dict[str, Any] | None:
    with db_session(settings) as session:
        source = session.scalar(
            select(Source).where(
                Source.workspace_id == workspace_id,
                Source.hostname == hostname,
                Source.enabled.is_(True),
            )
        )
        if source is None:
            return None
        return {"id": source.id, "name": source.name, "hostname": source.hostname}


def create_source(
    settings: Settings,
    workspace_id: str,
    name: str,
    hostname: str,
) -> dict[str, Any]:
    source = Source(
        id=str(uuid4()),
        workspace_id=workspace_id,
        name=name.strip(),
        hostname=normalize_hostname(hostname),
        enabled=True,
        created_at=timestamp(),
    )
    with db_session(settings) as session:
        session.add(source)
        session.flush()
        return {
            "id": source.id,
            "name": source.name,
            "hostname": source.hostname,
            "enabled": source.enabled,
            "created_at": source.created_at,
        }


def update_source_enabled(
    settings: Settings,
    workspace_id: str,
    source_id: str,
    enabled: bool,
) -> bool:
    with db_session(settings) as session:
        source = session.scalar(
            select(Source).where(
                Source.id == source_id,
                Source.workspace_id == workspace_id,
            )
        )
        if source is None:
            return False
        source.enabled = enabled
        return True


def delete_source(settings: Settings, workspace_id: str, source_id: str) -> bool:
    return update_source_enabled(settings, workspace_id, source_id, False)


def create_run(
    settings: Settings,
    workspace_id: str,
    source_id: str,
    source_url: str,
    user_id: str | None,
    *,
    status: str,
) -> dict[str, Any]:
    run = ExtractionRun(
        id=str(uuid4()),
        workspace_id=workspace_id,
        source_id=source_id,
        user_id=user_id,
        source_url=source_url,
        status=status,
        created_at=timestamp(),
    )
    with db_session(settings) as session:
        session.add(run)
        session.flush()
        return _run_summary(run)


def set_run_running(settings: Settings, run_id: str, workspace_id: str) -> bool:
    with db_session(settings) as session:
        run = session.scalar(
            select(ExtractionRun).where(
                ExtractionRun.id == run_id,
                ExtractionRun.workspace_id == workspace_id,
            )
        )
        if run is None:
            return False
        run.status = "running"
        return True


def set_run_task_id(
    settings: Settings,
    run_id: str,
    workspace_id: str,
    task_id: str,
) -> None:
    with db_session(settings) as session:
        run = session.scalar(
            select(ExtractionRun).where(
                ExtractionRun.id == run_id,
                ExtractionRun.workspace_id == workspace_id,
            )
        )
        if run is not None:
            run.queue_task_id = task_id


def finish_run(
    settings: Settings,
    run_id: str,
    workspace_id: str,
    *,
    status: str,
    duration_ms: int,
    result: dict[str, Any] | None = None,
    error: str | None = None,
) -> None:
    payload = result or {}
    with db_session(settings) as session:
        run = session.scalar(
            select(ExtractionRun).where(
                ExtractionRun.id == run_id,
                ExtractionRun.workspace_id == workspace_id,
            )
        )
        if run is None:
            return
        run.status = status
        run.content_type = payload.get("content_type")
        run.upstream_status = payload.get("upstream_status")
        run.title = payload.get("title")
        run.text_content = payload.get("text")
        run.result_json = (
            json.dumps(payload.get("data"), ensure_ascii=False)
            if "data" in payload
            else None
        )
        run.error = error
        run.finished_at = timestamp()
        run.duration_ms = duration_ms


def _run_summary(run: ExtractionRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "source_id": run.source_id,
        "source_url": run.source_url,
        "status": run.status,
        "content_type": run.content_type,
        "upstream_status": run.upstream_status,
        "title": run.title,
        "error": run.error,
        "created_at": run.created_at,
        "finished_at": run.finished_at,
        "duration_ms": run.duration_ms,
    }


def list_runs(
    settings: Settings,
    workspace_id: str,
    *,
    limit: int,
    offset: int,
    status: str | None = None,
    query: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    conditions = [ExtractionRun.workspace_id == workspace_id]
    if status:
        conditions.append(ExtractionRun.status == status)
    if query:
        needle = f"%{query}%"
        conditions.append(
            or_(ExtractionRun.source_url.ilike(needle), ExtractionRun.title.ilike(needle))
        )
    with db_session(settings) as session:
        total = session.scalar(
            select(func.count()).select_from(ExtractionRun).where(*conditions)
        ) or 0
        runs = session.scalars(
            select(ExtractionRun)
            .where(*conditions)
            .order_by(ExtractionRun.created_at.desc())
            .limit(limit)
            .offset(offset)
        ).all()
        return [_run_summary(run) for run in runs], int(total)


def get_run(
    settings: Settings,
    workspace_id: str,
    run_id: str,
) -> dict[str, Any] | None:
    with db_session(settings) as session:
        run = session.scalar(
            select(ExtractionRun).where(
                ExtractionRun.id == run_id,
                ExtractionRun.workspace_id == workspace_id,
            )
        )
        if run is None:
            return None
        item = _run_summary(run)
        if run.result_json is not None:
            item["data"] = json.loads(run.result_json)
        item["text"] = run.text_content
        return item


def delete_run(settings: Settings, workspace_id: str, run_id: str) -> bool:
    with db_session(settings) as session:
        run = session.scalar(
            select(ExtractionRun).where(
                ExtractionRun.id == run_id,
                ExtractionRun.workspace_id == workspace_id,
            )
        )
        if run is None:
            return False
        session.delete(run)
        return True


def overview(settings: Settings, workspace_id: str) -> dict[str, Any]:
    start_date = (utc_now().date() - timedelta(days=6)).isoformat()
    with db_session(settings) as session:
        total_row = session.execute(
            select(
                func.count(ExtractionRun.id),
                func.sum(case((ExtractionRun.status == "succeeded", 1), else_=0)),
                func.sum(case((ExtractionRun.status == "failed", 1), else_=0)),
                func.avg(
                    case(
                        (ExtractionRun.status == "succeeded", ExtractionRun.duration_ms),
                        else_=None,
                    )
                ),
                func.sum(case((ExtractionRun.status == "queued", 1), else_=0)),
                func.sum(case((ExtractionRun.status == "running", 1), else_=0)),
            ).where(ExtractionRun.workspace_id == workspace_id)
        ).one()
        source_count = session.scalar(
            select(func.count(Source.id)).where(
                Source.workspace_id == workspace_id,
                Source.enabled.is_(True),
            )
        ) or 0
        daily_rows = session.execute(
            select(
                func.substr(ExtractionRun.created_at, 1, 10).label("day"),
                func.count(ExtractionRun.id).label("total"),
                func.sum(
                    case((ExtractionRun.status == "succeeded", 1), else_=0)
                ).label("succeeded"),
            )
            .where(
                ExtractionRun.workspace_id == workspace_id,
                ExtractionRun.created_at >= start_date,
            )
            .group_by(func.substr(ExtractionRun.created_at, 1, 10))
        ).all()

    by_day = {row.day: row for row in daily_rows}
    today = utc_now().date()
    daily = []
    for offset in range(6, -1, -1):
        day = (today - timedelta(days=offset)).isoformat()
        row = by_day.get(day)
        daily.append(
            {
                "date": day,
                "total": int(row.total) if row else 0,
                "succeeded": int(row.succeeded or 0) if row else 0,
            }
        )

    total, succeeded, failed, average_ms, queued, running = total_row
    total = int(total or 0)
    succeeded = int(succeeded or 0)
    failed = int(failed or 0)
    return {
        "total_runs": total,
        "successful_runs": succeeded,
        "failed_runs": failed,
        "queued_runs": int(queued or 0),
        "running_runs": int(running or 0),
        "success_rate": round((succeeded / total) * 100, 1) if total else 0.0,
        "average_duration_ms": round(average_ms or 0),
        "enabled_sources": int(source_count),
        "daily": daily,
    }


def create_api_key(
    settings: Settings,
    workspace_id: str,
    user_id: str,
    name: str,
    scopes: list[str],
    expires_at: str | None,
) -> dict[str, Any]:
    raw_key = "df_live_" + secrets.token_urlsafe(36)
    prefix = raw_key[:18]
    key = ApiKey(
        id=str(uuid4()),
        workspace_id=workspace_id,
        user_id=user_id,
        name=name.strip(),
        prefix=prefix,
        key_hash=hash_token(raw_key),
        scopes_json=json.dumps(sorted(set(scopes))),
        created_at=timestamp(),
        expires_at=expires_at,
    )
    with db_session(settings) as session:
        session.add(key)
    return {
        "id": key.id,
        "name": key.name,
        "prefix": key.prefix,
        "scopes": sorted(set(scopes)),
        "created_at": key.created_at,
        "expires_at": key.expires_at,
        "key": raw_key,
    }


def list_api_keys(settings: Settings, workspace_id: str) -> list[dict[str, Any]]:
    with db_session(settings) as session:
        keys = session.scalars(
            select(ApiKey)
            .where(ApiKey.workspace_id == workspace_id)
            .order_by(ApiKey.created_at.desc())
        ).all()
        return [
            {
                "id": key.id,
                "name": key.name,
                "prefix": key.prefix,
                "scopes": json.loads(key.scopes_json),
                "created_at": key.created_at,
                "expires_at": key.expires_at,
                "last_used_at": key.last_used_at,
                "revoked_at": key.revoked_at,
            }
            for key in keys
        ]


def revoke_api_key(settings: Settings, workspace_id: str, key_id: str) -> bool:
    with db_session(settings) as session:
        key = session.scalar(
            select(ApiKey).where(
                ApiKey.id == key_id,
                ApiKey.workspace_id == workspace_id,
            )
        )
        if key is None:
            return False
        key.revoked_at = timestamp()
        return True


def authenticate_api_key(
    settings: Settings,
    raw_key: str,
) -> dict[str, Any] | None:
    digest = hash_token(raw_key)
    now = timestamp()
    with db_session(settings) as session:
        key = session.scalar(
            select(ApiKey).where(
                ApiKey.key_hash == digest,
                ApiKey.revoked_at.is_(None),
                or_(ApiKey.expires_at.is_(None), ApiKey.expires_at > now),
            )
        )
        if key is None:
            return None
        user = session.get(User, key.user_id)
        membership = session.scalar(
            select(Membership).where(
                Membership.user_id == key.user_id,
                Membership.workspace_id == key.workspace_id,
            )
        )
        if user is None or not user.is_active or membership is None:
            return None
        key.last_used_at = now
        return {
            "user_id": user.id,
            "username": user.username,
            "display_name": user.display_name,
            "role": membership.role,
            "workspace_id": key.workspace_id,
            "workspace_name": session.get(Workspace, key.workspace_id).name,
            "api_key_id": key.id,
            "scopes": json.loads(key.scopes_json),
        }


def record_audit(
    settings: Settings,
    workspace_id: str,
    actor_id: str | None,
    action: str,
    resource_type: str,
    resource_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    with db_session(settings) as session:
        session.add(
            AuditEvent(
                id=str(uuid4()),
                workspace_id=workspace_id,
                actor_id=actor_id,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                metadata_json=json.dumps(metadata or {}, ensure_ascii=False),
                created_at=timestamp(),
            )
        )


def list_audit_events(
    settings: Settings,
    workspace_id: str,
    *,
    limit: int,
    offset: int,
) -> tuple[list[dict[str, Any]], int]:
    with db_session(settings) as session:
        total = session.scalar(
            select(func.count()).select_from(AuditEvent).where(
                AuditEvent.workspace_id == workspace_id
            )
        ) or 0
        events = session.scalars(
            select(AuditEvent)
            .where(AuditEvent.workspace_id == workspace_id)
            .order_by(AuditEvent.created_at.desc())
            .limit(limit)
            .offset(offset)
        ).all()
        return (
            [
                {
                    "id": event.id,
                    "actor_id": event.actor_id,
                    "action": event.action,
                    "resource_type": event.resource_type,
                    "resource_id": event.resource_id,
                    "metadata": json.loads(event.metadata_json or "{}"),
                    "created_at": event.created_at,
                }
                for event in events
            ],
            int(total),
        )


def count_workspace_runs(settings: Settings, workspace_id: str) -> int:
    with db_session(settings) as session:
        return int(
            session.scalar(
                select(func.count()).select_from(ExtractionRun).where(
                    ExtractionRun.workspace_id == workspace_id
                )
            )
            or 0
        )


def runtime_settings(settings: Settings) -> dict[str, Any]:
    return {
        "environment": settings.environment,
        "database": get_database(settings).name,
        "database_url_configured": bool(settings.database_url),
        "queue_backend": settings.queue_backend,
        "queue_broker_configured": bool(settings.queue_redis_url),
        "request_timeout_seconds": settings.request_timeout_seconds,
        "max_response_bytes": settings.max_response_bytes,
        "max_concurrent_extractions": settings.max_concurrent_extractions,
        "session_ttl_hours": settings.session_ttl_hours,
        "secure_cookies": settings.secure_cookies,
        "api_version": "v2",
    }
