import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

from dataflow.config import Settings
from dataflow.security import normalize_hostname


@contextmanager
def connection(settings: Settings) -> Iterator[sqlite3.Connection]:
    path = Path(settings.database_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def initialize(settings: Settings) -> None:
    with connection(settings) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sources (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                hostname TEXT NOT NULL UNIQUE,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS extraction_runs (
                id TEXT PRIMARY KEY,
                source_id TEXT NOT NULL REFERENCES sources(id),
                source_url TEXT NOT NULL,
                status TEXT NOT NULL,
                content_type TEXT,
                upstream_status INTEGER,
                title TEXT,
                text_content TEXT,
                result_json TEXT,
                error TEXT,
                created_at TEXT NOT NULL,
                finished_at TEXT,
                duration_ms INTEGER
            );

            CREATE INDEX IF NOT EXISTS idx_runs_created_at
                ON extraction_runs(created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_runs_status
                ON extraction_runs(status);
            CREATE INDEX IF NOT EXISTS idx_runs_source
                ON extraction_runs(source_id);

            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_sessions_expiry
                ON sessions(expires_at);

            CREATE TABLE IF NOT EXISTS login_attempts (
                username TEXT PRIMARY KEY,
                failed_count INTEGER NOT NULL DEFAULT 0,
                window_started_at TEXT NOT NULL,
                blocked_until TEXT
            );
            """
        )
        for hostname in settings.allowed_hosts:
            try:
                host = normalize_hostname(hostname)
            except ValueError as exc:
                raise RuntimeError(
                    f"DATAFLOW_ALLOWED_HOSTS contains an invalid hostname: {hostname!r}"
                ) from exc
            exists = conn.execute(
                "SELECT id FROM sources WHERE hostname = ?", (host,)
            ).fetchone()
            if exists is None:
                conn.execute(
                    """
                    INSERT INTO sources (id, name, hostname, enabled, created_at)
                    VALUES (?, ?, ?, 1, ?)
                    """,
                    (str(uuid4()), host, host, _now()),
                )


def _now() -> str:
    return datetime.now(UTC).isoformat()


def list_sources(settings: Settings) -> list[dict[str, Any]]:
    with connection(settings) as conn:
        rows = conn.execute(
            """
            SELECT id, name, hostname, enabled, created_at
            FROM sources ORDER BY name COLLATE NOCASE
            """
        ).fetchall()
    return [dict(row) for row in rows]


def get_enabled_source(settings: Settings, hostname: str) -> dict[str, Any] | None:
    with connection(settings) as conn:
        row = conn.execute(
            """
            SELECT id, name, hostname, enabled, created_at
            FROM sources WHERE hostname = ? AND enabled = 1
            """,
            (hostname,),
        ).fetchone()
    return dict(row) if row else None


def create_source(settings: Settings, name: str, hostname: str) -> dict[str, Any]:
    source = {
        "id": str(uuid4()),
        "name": name.strip(),
        "hostname": normalize_hostname(hostname),
        "enabled": 1,
        "created_at": _now(),
    }
    with connection(settings) as conn:
        conn.execute(
            """
            INSERT INTO sources (id, name, hostname, enabled, created_at)
            VALUES (:id, :name, :hostname, :enabled, :created_at)
            """,
            source,
        )
    return source


def update_source_enabled(settings: Settings, source_id: str, enabled: bool) -> bool:
    with connection(settings) as conn:
        cursor = conn.execute(
            "UPDATE sources SET enabled = ? WHERE id = ?",
            (int(enabled), source_id),
        )
    return cursor.rowcount == 1


def delete_source(settings: Settings, source_id: str) -> bool:
    return update_source_enabled(settings, source_id, False)


def create_run(settings: Settings, source_id: str, source_url: str) -> dict[str, Any]:
    run = {
        "id": str(uuid4()),
        "source_id": source_id,
        "source_url": source_url,
        "status": "running",
        "created_at": _now(),
    }
    with connection(settings) as conn:
        conn.execute(
            """
            INSERT INTO extraction_runs (id, source_id, source_url, status, created_at)
            VALUES (:id, :source_id, :source_url, :status, :created_at)
            """,
            run,
        )
    return run


def finish_run(
    settings: Settings,
    run_id: str,
    *,
    status: str,
    duration_ms: int,
    result: dict[str, Any] | None = None,
    error: str | None = None,
) -> None:
    payload = result or {}
    with connection(settings) as conn:
        conn.execute(
            """
            UPDATE extraction_runs
            SET status = ?, content_type = ?, upstream_status = ?, title = ?,
                text_content = ?, result_json = ?, error = ?, finished_at = ?,
                duration_ms = ?
            WHERE id = ?
            """,
            (
                status,
                payload.get("content_type"),
                payload.get("upstream_status"),
                payload.get("title"),
                payload.get("text"),
                json.dumps(payload.get("data"), ensure_ascii=False)
                if "data" in payload
                else None,
                error,
                _now(),
                duration_ms,
                run_id,
            ),
        )


def _run_summary(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "source_id": row["source_id"],
        "source_url": row["source_url"],
        "status": row["status"],
        "content_type": row["content_type"],
        "upstream_status": row["upstream_status"],
        "title": row["title"],
        "error": row["error"],
        "created_at": row["created_at"],
        "finished_at": row["finished_at"],
        "duration_ms": row["duration_ms"],
    }


def list_runs(
    settings: Settings,
    *,
    limit: int,
    offset: int,
    status: str | None = None,
    query: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    clauses: list[str] = []
    values: list[Any] = []
    if status:
        clauses.append("status = ?")
        values.append(status)
    if query:
        clauses.append("(source_url LIKE ? OR title LIKE ?)")
        values.extend((f"%{query}%", f"%{query}%"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with connection(settings) as conn:
        total = conn.execute(
            f"SELECT COUNT(*) AS count FROM extraction_runs {where}", values
        ).fetchone()["count"]
        rows = conn.execute(
            f"""
            SELECT * FROM extraction_runs {where}
            ORDER BY created_at DESC LIMIT ? OFFSET ?
            """,
            [*values, limit, offset],
        ).fetchall()
    return [_run_summary(row) for row in rows], int(total)


def get_run(settings: Settings, run_id: str) -> dict[str, Any] | None:
    with connection(settings) as conn:
        row = conn.execute(
            "SELECT * FROM extraction_runs WHERE id = ?", (run_id,)
        ).fetchone()
    if row is None:
        return None
    item = _run_summary(row)
    if row["result_json"] is not None:
        item["data"] = json.loads(row["result_json"])
    item["text"] = row["text_content"]
    return item


def delete_run(settings: Settings, run_id: str) -> bool:
    with connection(settings) as conn:
        cursor = conn.execute("DELETE FROM extraction_runs WHERE id = ?", (run_id,))
    return cursor.rowcount == 1


def overview(settings: Settings) -> dict[str, Any]:
    with connection(settings) as conn:
        totals = conn.execute(
            """
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN status = 'succeeded' THEN 1 ELSE 0 END) AS succeeded,
                   SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed,
                   AVG(CASE WHEN status = 'succeeded' THEN duration_ms END) AS average_ms
            FROM extraction_runs
            """
        ).fetchone()
        source_count = conn.execute(
            "SELECT COUNT(*) AS count FROM sources WHERE enabled = 1"
        ).fetchone()["count"]
        rows = conn.execute(
            """
            SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS total,
                   SUM(CASE WHEN status = 'succeeded' THEN 1 ELSE 0 END) AS succeeded
            FROM extraction_runs
            WHERE created_at >= ?
            GROUP BY substr(created_at, 1, 10)
            """,
            ((datetime.now(UTC).date() - timedelta(days=6)).isoformat(),),
        ).fetchall()

    by_day = {row["day"]: row for row in rows}
    today = datetime.now(UTC).date()
    daily = []
    for offset in range(6, -1, -1):
        day = (today - timedelta(days=offset)).isoformat()
        row = by_day.get(day)
        daily.append(
            {
                "date": day,
                "total": int(row["total"]) if row else 0,
                "succeeded": int(row["succeeded"] or 0) if row else 0,
            }
        )

    total = int(totals["total"] or 0)
    succeeded = int(totals["succeeded"] or 0)
    failed = int(totals["failed"] or 0)
    return {
        "total_runs": total,
        "successful_runs": succeeded,
        "failed_runs": failed,
        "success_rate": round((succeeded / total) * 100, 1) if total else 0.0,
        "average_duration_ms": round(totals["average_ms"] or 0),
        "enabled_sources": int(source_count),
        "daily": daily,
    }


def create_session(settings: Settings, token: str, username: str) -> str:
    created_at = _now()
    expires_at = (
        datetime.now(UTC) + timedelta(hours=settings.session_ttl_hours)
    ).isoformat()
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with connection(settings) as conn:
        conn.execute(
            """
            INSERT INTO sessions (token_hash, username, expires_at, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (token_hash, username, expires_at, created_at),
        )
    return expires_at


def get_session(settings: Settings, token: str) -> dict[str, str] | None:
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = _now()
    with connection(settings) as conn:
        conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
        row = conn.execute(
            """
            SELECT username, expires_at FROM sessions
            WHERE token_hash = ? AND expires_at > ?
            """,
            (token_hash, now),
        ).fetchone()
    return dict(row) if row else None


def delete_session(settings: Settings, token: str) -> None:
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with connection(settings) as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))


def login_retry_after(settings: Settings, username: str) -> int:
    now = datetime.now(UTC)
    with connection(settings) as conn:
        row = conn.execute(
            "SELECT blocked_until FROM login_attempts WHERE username = ?",
            (username,),
        ).fetchone()
    if row is None or row["blocked_until"] is None:
        return 0
    blocked_until = datetime.fromisoformat(row["blocked_until"])
    return max(0, int((blocked_until - now).total_seconds()))


def record_login_attempt(settings: Settings, username: str, succeeded: bool) -> None:
    now = datetime.now(UTC)
    now_text = now.isoformat()
    with connection(settings) as conn:
        if succeeded:
            conn.execute("DELETE FROM login_attempts WHERE username = ?", (username,))
            return

        row = conn.execute(
            """
            SELECT failed_count, window_started_at, blocked_until
            FROM login_attempts WHERE username = ?
            """,
            (username,),
        ).fetchone()

        if row is None:
            conn.execute(
                """
                INSERT INTO login_attempts (username, failed_count, window_started_at)
                VALUES (?, 1, ?)
                """,
                (username, now_text),
            )
            return

        window_start = datetime.fromisoformat(row["window_started_at"])
        if now - window_start >= timedelta(minutes=settings.login_window_minutes):
            count = 1
            window_start_text = now_text
        else:
            count = int(row["failed_count"]) + 1
            window_start_text = row["window_started_at"]

        blocked_until = None
        if count >= settings.login_max_attempts:
            blocked_until = (
                now + timedelta(minutes=settings.login_window_minutes)
            ).isoformat()

        conn.execute(
            """
            UPDATE login_attempts
            SET failed_count = ?, window_started_at = ?, blocked_until = ?
            WHERE username = ?
            """,
            (count, window_start_text, blocked_until, username),
        )
