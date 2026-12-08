# DataFlow — Resilient Data Collection Workspace

DataFlow is a small full-stack application for collecting structured information from explicitly trusted web sources. It combines an asynchronous FastAPI extraction service with a Next.js dashboard for source governance, extraction history, and result inspection.

It is designed around a deliberate constraint: **DataFlow is not an unrestricted URL-fetching proxy.** Operators must explicitly allowlist each hostname before it can be queried.

## What it includes

- **Dashboard:** overview metrics, seven-day activity, quick extraction, searchable run history, result inspection, source registry, and runtime settings.
- **Authentication:** one operator account configured through environment variables, random server-side sessions, SHA-256 session-token digests in SQLite, HttpOnly/SameSite cookies, and persistent login throttling.
- **Source registry:** exact-host allowlisting, enable/disable controls, DNS resolution checks, HTTPS-only URLs, and standard HTTPS port enforcement.
- **Extraction pipeline:** asynchronous HTTPX requests, bounded retries and timeouts, disabled redirects, streaming response-size limits, JSON parsing, and HTML text extraction.
- **Persistence:** SQLite records for sources, extraction runs, results, and sessions, with WAL mode and indexes for history queries.
- **Operations:** health and readiness endpoints, response security headers, Dockerfiles, Compose deployment, and GitHub Actions checks.

## Technology

- Python 3.11+, FastAPI, Pydantic Settings, HTTPX, Beautiful Soup, Tenacity, SQLite
- Next.js App Router, React, TypeScript
- Docker and Docker Compose
- Pytest and Ruff

## Repository layout

    .
    ├── src/dataflow/
    │   ├── main.py
    │   ├── config.py
    │   ├── schemas.py
    │   ├── security.py
    │   ├── extractors.py
    │   ├── service.py
    │   └── store.py
    ├── tests/
    ├── dashboard/
    │   ├── app/
    │   └── components/
    ├── Dockerfile
    ├── docker-compose.yml
    ├── .env.example
    └── pyproject.toml

## Run locally

### 1. Configure the API

    python -m venv .venv
    source .venv/bin/activate
    pip install -e ".[dev]"
    cp .env.example .env

Edit .env. Set a unique dashboard password and restrict the host list to sites you own or are authorized to collect from.

    DATAFLOW_ENVIRONMENT=development
    DATAFLOW_DATABASE_PATH=./data/dataflow.sqlite3
    DATAFLOW_ALLOWED_HOSTS=["example.com","api.example.com"]
    DATAFLOW_TRUSTED_ORIGINS=["http://localhost:3000"]
    DATAFLOW_DASHBOARD_USERNAME=admin
    DATAFLOW_DASHBOARD_PASSWORD=use-a-long-unique-secret-here
    DATAFLOW_SECURE_COOKIES=false

Start the API:

    uvicorn dataflow.main:app --reload --host 127.0.0.1 --port 8000

### 2. Run the dashboard

In a second terminal:

    cd dashboard
    npm install
    npm run dev

Open http://localhost:3000. The Next.js rewrite proxies /api/* requests to the local FastAPI service. Sign in with DATAFLOW_DASHBOARD_USERNAME and DATAFLOW_DASHBOARD_PASSWORD.

Development API documentation is available at http://127.0.0.1:8000/docs.

## Docker Compose

Compose starts the API and dashboard as separate services and stores the SQLite database in a named volume.

    cp .env.example .env
    # Edit .env and configure the dashboard credentials and permitted hosts.
    docker compose up --build -d

Open http://localhost:3000 for a local self-hosted deployment.

For an internet-facing deployment, put the dashboard behind a TLS reverse proxy, set DATAFLOW_ENVIRONMENT=production, set DATAFLOW_SECURE_COOKIES=true, and configure DATAFLOW_TRUSTED_ORIGINS with the exact public dashboard origin (for example, https://dataflow.example.com). Use a strong unique DATAFLOW_DASHBOARD_PASSWORD (at least 24 characters). Do not publish the API container port directly. Terminate TLS at a maintained reverse proxy and restrict administrative access at the network layer.

The API container runs as a non-root user. The dashboard container runs as a non-root user. The API process is intentionally configured with one worker because the current storage and coordination model is single-node SQLite.

## Dashboard guide

### Overview
The overview presents total runs, success rate, average successful extraction duration, enabled sources, and the previous seven days of activity. The quick action starts a new extraction.

### Sources
Register a display name and exact DNS hostname. The hostname must resolve to public IP addresses when it is added. Disable a source to immediately prevent new extraction requests from using it. Subdomains are not implicitly trusted.

### Runs
Search by source URL or page title, filter by status, inspect a full result, copy the output, download the result as JSON, and delete an individual run record.

### Settings
Inspect the live timeout, response-size, concurrency, session, storage, and cookie configuration.

## API

All application routes are under /api/v1 and require a valid dashboard session, except the login and logout routes.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| POST | /api/v1/auth/login | Create a dashboard session |
| POST | /api/v1/auth/logout | Revoke the current session |
| GET | /api/v1/auth/me | Identify the current session |
| GET | /api/v1/overview | Dashboard metrics and daily totals |
| GET, POST | /api/v1/sources | List or register allowed hosts |
| PATCH | /api/v1/sources/{id}?enabled=true | Enable or disable a source |
| DELETE | /api/v1/sources/{id} | Disable a source |
| POST | /api/v1/extractions | Extract and persist a result |
| GET | /api/v1/extractions | Search and paginate extraction history |
| GET | /api/v1/extractions/{id} | Read a stored extraction result |
| DELETE | /api/v1/extractions/{id} | Delete an extraction record |
| GET | /api/v1/settings | Read non-secret runtime settings |

Operational endpoints:

- GET /health — process liveness.
- GET /health/ready — database readiness.

Extraction request:

    {
      "url": "https://example.com/catalog"
    }

The URL must use HTTPS on port 443 and its exact hostname must be registered and enabled. Redirects are rejected. JSON responses are returned as parsed data. HTML responses are converted to a page title and normalized text. Other media types are rejected.

## Configuration reference

| Variable | Default | Description |
| --- | --- | --- |
| DATAFLOW_ENVIRONMENT | development | Use production for production safeguards |
| DATAFLOW_DATABASE_PATH | ./data/dataflow.sqlite3 | SQLite database path |
| DATAFLOW_ALLOWED_HOSTS | [] | JSON array of initial hostnames seeded into the source registry |
| DATAFLOW_TRUSTED_ORIGINS | [] | JSON array of exact dashboard origins allowed for state-changing requests |
| DATAFLOW_REQUEST_TIMEOUT_SECONDS | 15 | Per-attempt upstream timeout, maximum 60 |
| DATAFLOW_MAX_RESPONSE_BYTES | 2000000 | Maximum decompressed response body size |
| DATAFLOW_MAX_CONCURRENT_EXTRACTIONS | 4 | In-process extraction concurrency limit |
| DATAFLOW_DASHBOARD_USERNAME | admin | Dashboard login username |
| DATAFLOW_DASHBOARD_PASSWORD | empty | Dashboard password; must be set |
| DATAFLOW_SESSION_TTL_HOURS | 12 | Session lifetime |
| DATAFLOW_SECURE_COOKIES | false | Must be true in production behind HTTPS |
| DATAFLOW_LOGIN_MAX_ATTEMPTS | 5 | Failed sign-ins before temporary lockout |
| DATAFLOW_LOGIN_WINDOW_MINUTES | 15 | Login failure window and lockout duration |

Never commit .env files, credentials, database files, or real source secrets.

## Tests and quality checks

    python -m pip install -e ".[dev]"
    pytest -q
    ruff check .

Dashboard:

    cd dashboard
    npm install
    npm run typecheck
    npm run build

GitHub Actions runs backend tests/lint and dashboard typecheck/build on pushes and pull requests.

## Security model and production boundaries

DataFlow is a **production-oriented single-node baseline, not a fully hardened multi-tenant SaaS platform**.

- Host allowlisting is exact-match; redirects are disabled; only HTTPS on port 443 is accepted.
- The application resolves allowlisted hosts and rejects non-global IP addresses. The HTTP client then performs its own DNS resolution when connecting, so a DNS rebinding or time-of-check/time-of-use race is still possible. Enforce outbound network policies at the infrastructure layer as an additional SSRF control.
- The source registry is an application control, not a legal authorization mechanism. Collect only from sources you own or have permission to access. Respect terms, privacy obligations, and rate limits.
- Dashboard authentication is a single operator identity from environment variables. There is no multi-user identity provider, role model, API-key issuance, or tenant isolation yet.
- Runs execute synchronously in API requests. A request can occupy one of the configured in-process slots while the upstream source responds. There is no durable job queue or worker pool.
- SQLite and one API worker are appropriate for a small, single-node deployment. Do not scale API replicas or workers against the same SQLite file. Move to PostgreSQL and a durable queue before horizontal scaling or multi-tenant use.
- Login throttling is persisted per username. Extraction quotas and distributed rate limiting are not implemented.
- Automated backups, retention policies, metrics export, centralized tracing, and a full operational security review are still required for a larger internet-facing installation.
- Put the dashboard behind TLS, protect its access at the reverse proxy/network layer, keep dependencies patched, and back up the persistent data volume.

## Roadmap

- PostgreSQL persistence and schema migrations.
- Durable queue-backed jobs with worker processes and retry visibility.
- Multi-user accounts, role-based access, tenant boundaries, and API keys.
- Source-specific extraction profiles and structured field mapping.
- Distributed rate limiting, quotas, retention controls, and audit exports.
- Metrics, tracing, alerting, and integration/e2e test coverage.

## Author

[BarakatNizar](https://github.com/BarakatNizar)
