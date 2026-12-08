# DataFlow — Resilient Data Collection Workspace

DataFlow is a workspace-based data collection platform for teams and developers who need controlled extraction, saved results, auditability, and an API for downstream integrations.

It combines an asynchronous FastAPI service, a Next.js dashboard, a provider-driven persistence layer, and optional queue-backed workers.

**DataFlow is not an unrestricted URL-fetching proxy.** A workspace administrator must explicitly register and enable each hostname before it can be queried.

## Platform capabilities

### Dashboard and workspace management

- Overview statistics, success rates, processing times, and seven-day activity.
- Searchable, filterable extraction history with result inspection and JSON download.
- Workspace source registry with exact-host allowlisting and enable/disable controls.
- Multiple workspaces with isolated sources, runs, members, keys, and audit history.
- Owner, administrator, and member roles.
- Workspace member management.
- Database-backed per-workspace extraction request limits, enforced across API replicas.
- Scoped API key creation, one-time secret display, expiration, and revocation.
- Audit events for authentication, sources, extractions, member changes, and API keys.
- Runtime visibility for the selected database and queue providers.

### Extraction engine

- Async HTTP requests with timeouts, retries, and concurrency controls.
- JSON and HTML extraction with Beautiful Soup.
- Exact-host allowlisting, HTTPS-only URLs, port 443 enforcement, and redirect rejection.
- DNS resolution checks that reject every non-public address in the answer set.
- Validated IP addresses are pinned into the HTTP connector. The connector does not perform a second DNS lookup, closing the DNS rebinding check/use gap.
- Streaming response-size limits apply to decompressed response content.
- Sensitive query-string parameters are redacted before extraction URLs are stored in history.
- Extraction results are recorded as queued, running, succeeded, or failed.

### Provider architecture

Providers are selected by deployment configuration. The application does not silently switch databases or move records.

| Capability | Simple deployment | Scaled deployment |
| --- | --- | --- |
| Persistence | SQLite | PostgreSQL |
| Job execution | Inline HTTP request | Celery workers |
| Broker | Not required | Redis |
| API workers | One process | Multiple processes/replicas with PostgreSQL |
| Data migration | Not required | Explicit dataflow migrate-db command |

The provider choices are independent: SQLite can use the Celery queue, and PostgreSQL can be used with inline jobs. PostgreSQL plus Redis-backed workers is the recommended profile for a team installation with background processing.

## Technology

- Python 3.11+, FastAPI, SQLAlchemy 2, Alembic
- PostgreSQL via psycopg 3 or SQLite via SQLAlchemy
- aiohttp with a pinned DNS resolver, HTTPX-compatible parsing, Beautiful Soup, Tenacity
- Celery and Redis for durable queued execution
- Next.js App Router, React, TypeScript
- Docker and Docker Compose
- Pytest and Ruff

## Repository layout

    .
    ├── src/dataflow/
    │   ├── main.py
    │   ├── config.py
    │   ├── database.py
    │   ├── models.py
    │   ├── schemas.py
    │   ├── security.py
    │   ├── extractors.py
    │   ├── service.py
    │   ├── queueing.py
    │   ├── outbox.py
    │   ├── tasks.py
    │   └── store.py
    ├── migrations/
    ├── tests/
    ├── dashboard/
    ├── Dockerfile
    ├── docker-compose.yml
    ├── docker-compose.postgres.yml
    ├── docker-compose.queue.yml
    ├── .env.example
    └── pyproject.toml

## Quick start: SQLite and inline execution

This is the smallest self-hosted profile and is suitable for local development, evaluation, and a single-node installation.

1. Copy the environment template:

       cp .env.example .env

2. Replace the dashboard password with a unique secret. Configure DATAFLOW_ALLOWED_HOSTS with the exact hostnames you are authorized to collect from.

3. Start the services:

       docker compose up --build -d

4. Open http://localhost:3000 and sign in with DATAFLOW_DASHBOARD_USERNAME and DATAFLOW_DASHBOARD_PASSWORD.

The API is not published to the host in the default Compose file. The dashboard proxies its API requests over the private Compose network.

## Choose a different provider profile

### PostgreSQL with inline extraction

Set a strong random POSTGRES_PASSWORD in .env, then run:

    docker compose -f docker-compose.yml -f docker-compose.postgres.yml up --build -d

The PostgreSQL service uses a persistent named volume. The API migrates the schema on startup and uses a bounded SQLAlchemy connection pool.

### SQLite with Celery and Redis

Set a strong random REDIS_PASSWORD and a Fernet encryption key in .env. Generate the key with:

    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

Store it as DATAFLOW_QUEUE_ENCRYPTION_KEY. Keep the same key available to the API and worker, back it up securely, and do not rotate it while encrypted outbox events or queued tasks remain. Then run:

    docker compose -f docker-compose.yml -f docker-compose.queue.yml --profile queued up --build -d

The API records a queued run. A separate Celery worker processes it, and the dashboard refreshes queued/running runs automatically.

### PostgreSQL with Celery and Redis

Set POSTGRES_PASSWORD, REDIS_PASSWORD, and DATAFLOW_QUEUE_ENCRYPTION_KEY, then run:

    docker compose \
      -f docker-compose.yml \
      -f docker-compose.postgres.yml \
      -f docker-compose.queue.yml \
      --profile queued up --build -d

This is the recommended production-oriented profile for a small team installation.

### Select providers outside Docker

The provider settings are also usable for direct deployments:

    DATAFLOW_DATABASE_URL=postgresql+psycopg://user:password@db-host:5432/dataflow
    DATAFLOW_QUEUE_BACKEND=celery
    DATAFLOW_QUEUE_REDIS_URL=redis://:password@redis-host:6379/0
    DATAFLOW_QUEUE_ENCRYPTION_KEY=<Fernet-generated-key>

Supported database URL forms:

- sqlite+pysqlite with a local file.
- postgresql+psycopg with a PostgreSQL host.

postgres:// and postgresql:// URLs are normalized to the psycopg 3 SQLAlchemy driver. Unsupported database schemes fail during provider initialization.

Supported queue backends:

- inline: execute the extraction during the API request.
- celery: persist a queued run and encrypted outbox event in one database transaction, then dispatch to the Redis-backed Celery worker.

## Data migration when changing database providers

Changing DATAFLOW_DATABASE_URL does not copy data. Keep the existing database until the migration is verified.

Install DataFlow and configure the source and target URLs:

    dataflow migrate-db \
      --source-url "sqlite+pysqlite:////absolute/path/dataflow.sqlite3" \
      --target-url "postgresql+psycopg://user:password@host:5432/dataflow"

The command:

1. Runs the current Alembic schema migration against both databases.
2. Refuses to write into a target that already contains application records.
3. Copies rows in dependency order and in bounded batches.
4. Preserves IDs, memberships, sources, extraction history, sessions, API keys, and audit events.
5. Leaves the source database unchanged.

After copying, point the API at the target URL and verify user sign-in, sources, history, API keys, and the audit log before retiring the old database.

For a production cutover, pause API writes and workers first, wait for queued jobs to finish (or intentionally migrate their queue separately), take a verified backup, run the data copy, switch configuration, and validate the target. The command intentionally does not copy Redis broker messages.

## Authentication and workspaces

The first startup creates a workspace and an owner account using:

- DATAFLOW_DASHBOARD_USERNAME
- DATAFLOW_DASHBOARD_PASSWORD
- DATAFLOW_WORKSPACE_NAME

In production, the initial password must contain at least 24 characters. It is used only when creating the first user; changing the environment variable later does not reset an existing user password.

Password hashes use Argon2. Sessions use random bearer tokens stored as SHA-256 digests and sent using HttpOnly, SameSite cookies. Failed sign-ins are rate-limited per account and client IP and persisted in the selected database.

Workspace roles:

- **Owner:** full workspace control; at least one owner must remain.
- **Admin:** manage sources, members, API keys, and audit history.
- **Member:** use enabled sources and inspect workspace extraction results.

Every source, run, membership, API key, and audit query is constrained by the active workspace. A user can belong to more than one workspace and switch between them.

## API

All application routes are under /api/v1. Dashboard session cookies authenticate browser requests. Scoped API keys authenticate programmatic requests using:

    Authorization: Bearer df_live_...

| Method | Endpoint | Purpose |
| --- | --- | --- |
| POST | /api/v1/auth/login | Create a session |
| POST | /api/v1/auth/logout | Revoke the current session |
| POST | /api/v1/auth/change-password | Change the current user's password and revoke other sessions |
| GET | /api/v1/auth/me | Current user and workspace memberships |
| GET, POST | /api/v1/workspaces | List or create workspaces |
| POST | /api/v1/workspaces/{id}/switch | Switch active workspace |
| GET | /api/v1/overview | Workspace dashboard metrics |
| GET, POST | /api/v1/sources | List or register allowed hosts |
| PATCH | /api/v1/sources/{id}?enabled=true | Enable or disable a source |
| DELETE | /api/v1/sources/{id} | Disable a source |
| POST | /api/v1/extractions | Execute or enqueue an extraction |
| GET | /api/v1/extractions | Search and paginate extraction history |
| GET | /api/v1/extractions/{id} | Read one stored result |
| DELETE | /api/v1/extractions/{id} | Delete an extraction record |
| GET, POST | /api/v1/members | List or add workspace members |
| PATCH, DELETE | /api/v1/members/{membership_id} | Change a role or remove membership |
| GET, POST | /api/v1/api-keys | List or create scoped API keys |
| DELETE | /api/v1/api-keys/{id} | Revoke an API key |
| GET | /api/v1/audit | Read workspace audit events |
| GET | /api/v1/settings | Read non-secret runtime settings |

API key scopes:

- extractions:create
- extractions:read
- sources:read

The raw API key is returned only once on creation. Only a SHA-256 digest and a short prefix are stored.

Operational endpoints:

- GET /health — liveness.
- GET /health/ready — configured database readiness.

Extraction request:

    {
      "url": "https://example.com/catalog"
    }

The URL must use HTTPS on port 443 and its exact hostname must be registered and enabled in the active workspace. Redirects are rejected. JSON is returned as parsed data; HTML is converted to a title and normalized text. Other media types are rejected.

## Configuration reference

| Variable | Default | Description |
| --- | --- | --- |
| DATAFLOW_ENVIRONMENT | development | Use production for production safeguards |
| DATAFLOW_DATABASE_URL | empty | Optional SQLAlchemy database URL; blank uses SQLite |
| DATAFLOW_DATABASE_PATH | ./data/dataflow.sqlite3 | SQLite database file when no URL is supplied |
| DATAFLOW_DATABASE_POOL_SIZE | 10 | PostgreSQL pool size |
| DATAFLOW_DATABASE_MAX_OVERFLOW | 20 | PostgreSQL pool overflow |
| DATAFLOW_QUEUE_BACKEND | inline | inline or celery |
| DATAFLOW_QUEUE_REDIS_URL | empty | Redis broker/result backend for Celery |
| DATAFLOW_QUEUE_ENCRYPTION_KEY | empty | Fernet key used to encrypt source URLs in outbox and broker payloads; required by Celery |
| DATAFLOW_QUEUE_CONCURRENCY | 2 | Celery worker concurrency in Compose |
| DATAFLOW_ALLOWED_HOSTS | [] | JSON array of initial hostnames seeded into the first workspace |
| DATAFLOW_TRUSTED_ORIGINS | [] | JSON array of exact dashboard origins allowed for state-changing requests |
| DATAFLOW_REQUEST_TIMEOUT_SECONDS | 15 | Per-attempt request timeout |
| DATAFLOW_MAX_RESPONSE_BYTES | 2000000 | Maximum decompressed response body size |
| DATAFLOW_MAX_CONCURRENT_EXTRACTIONS | 4 | In-process extraction concurrency |
| DATAFLOW_MAX_EXTRACTIONS_PER_MINUTE | 30 | Fixed-window extraction requests allowed per workspace per minute |
| DATAFLOW_DASHBOARD_USERNAME | admin | Initial owner username |
| DATAFLOW_DASHBOARD_PASSWORD | empty | Initial owner password; 24+ characters in production |
| DATAFLOW_WORKSPACE_NAME | My workspace | Initial workspace name |
| DATAFLOW_SESSION_TTL_HOURS | 12 | Session lifetime |
| DATAFLOW_SECURE_COOKIES | false | Must be true in production behind HTTPS |
| DATAFLOW_LOGIN_MAX_ATTEMPTS | 5 | Failed sign-ins before lockout |
| DATAFLOW_LOGIN_WINDOW_MINUTES | 15 | Login attempt counting window |
| DATAFLOW_LOGIN_BLOCK_MINUTES | 15 | Temporary sign-in lockout |

Never commit .env files, passwords, database URLs, API keys, or database files. Compose passes the Redis password into the container at runtime; restrict access to the Docker daemon and runtime environment, since those remain trusted administrative boundaries.

## Database migrations and persistence

Alembic manages schema revisions, including the transactional outbox and worker leases. The API applies pending migrations during startup; PostgreSQL advisory locks serialize migrations and first-workspace bootstrap across replicas. Celery workers only verify database readiness and never run schema migrations. Back up the database before deploying schema changes.

SQLite uses WAL mode, foreign-key enforcement, a busy timeout, and one API worker. Do not mount one SQLite file across multiple hosts or run multiple API workers against the same file.

PostgreSQL supports connection pooling, multiple API processes, and multiple application replicas. A shared PostgreSQL database is the recommended persistence provider for scaled installations.

## Backups

SQLite:

    docker compose exec -T api python -c "import sqlite3; source=sqlite3.connect('/data/dataflow.sqlite3'); target=sqlite3.connect('/data/backup.sqlite3'); source.backup(target); target.close(); source.close()"
    docker compose cp api:/data/backup.sqlite3 ./dataflow-backup.sqlite3

PostgreSQL:

    docker compose -f docker-compose.yml -f docker-compose.postgres.yml exec -T postgres pg_dump -U dataflow dataflow > dataflow-backup.sql

Test restore procedures regularly. A backup that has never been restored is not a verified backup.

## Run tests and quality checks

    python -m pip install -e ".[dev]"
    pytest -q
    ruff check .

Dashboard:

    cd dashboard
    npm install
    npm run typecheck
    npm run build

GitHub Actions runs backend tests on SQLite and PostgreSQL, dashboard type checking and production build, Compose profile validation, both image builds, and a container login/overview smoke test.

## Production deployment checklist

- Use PostgreSQL and a Redis-backed Celery worker for multi-process/team deployments.
- Set a unique bootstrap password, PostgreSQL password, Redis password, and exact trusted dashboard origins.
- Set DATAFLOW_ENVIRONMENT=production and DATAFLOW_SECURE_COOKIES=true.
- Put the dashboard behind TLS at a maintained reverse proxy. Restrict access to the API and database networks.
- Do not expose PostgreSQL, Redis, or the FastAPI container directly to the public internet.
- Configure outbound egress restrictions as defense in depth, even though DataFlow pins validated DNS addresses.
- Configure automated database backups and test restores.
- Monitor API errors, queue depth, worker health, database capacity, and storage growth.
- Apply dependency and base-image updates regularly.
- Collect only from sources you own or are authorized to access, respecting source terms and rate limits.

The Celery publisher uses a transactional database outbox with retry leases. Worker claims are idempotent and recover stale running jobs after a worker process is lost. Workers re-check source enablement immediately before fetching, so a disabled source is not used by an already queued job. Outbox payloads are Fernet-encrypted at rest in the database and in transit through Redis; preserve the encryption key securely and drain queued messages before rotating it.

The repository provides a production-oriented deployment baseline. A public SaaS launch still requires operational choices such as a managed email provider for account recovery/invitations, external observability/alerting, documented incident response, and capacity/security review for the actual deployment environment.

## Author

[BarakatNizar](https://github.com/BarakatNizar)
