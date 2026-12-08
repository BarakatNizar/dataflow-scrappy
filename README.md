# DataFlow — Resilient Data Collection API

DataFlow is a Python API for collecting structured information from explicitly allowlisted HTTP sources. It provides a small extraction pipeline with input validation, bounded network timeouts, retry handling, and normalized JSON/HTML results.

The initial version is intentionally a focused backend service, not a general-purpose crawler. Outbound requests are restricted to hosts configured by the operator.

## Initial scope

- FastAPI application with versioned extraction endpoints.
- JSON and HTML response handling.
- Allowlisted source hosts configured through environment variables.
- URL validation, redirect disabling, and bounded request timeouts.
- Retry handling for transient network failures.
- Normalized extraction response with source metadata.
- Automated tests for URL policy and extraction behavior.

## Technology

- Python 3.11+
- FastAPI and Pydantic Settings
- HTTPX for asynchronous HTTP
- Beautiful Soup for HTML parsing
- Tenacity for bounded retries
- Pytest and Ruff

## Project layout

```text
.
├── src/dataflow/
│   ├── main.py
│   ├── config.py
│   ├── schemas.py
│   ├── security.py
│   ├── extractors.py
│   └── service.py
├── tests/
├── .env.example
├── pyproject.toml
└── README.md
```

## Getting started

```bash
git clone https://github.com/BarakatNizar/dataflow-scrappy.git
cd dataflow-scrappy
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

Set `DATAFLOW_ALLOWED_HOSTS` to a comma-separated list of source hostnames you control or are authorized to collect from. For example:

```env
DATAFLOW_ALLOWED_HOSTS=example.com,api.example.com
DATAFLOW_REQUEST_TIMEOUT_SECONDS=15
DATAFLOW_MAX_RESPONSE_BYTES=2000000
```

Start the API:

```bash
uvicorn dataflow.main:app --reload
```

Open the interactive API documentation at `http://127.0.0.1:8000/docs`.

## API

### Health

`GET /health`

### Extract a source

`POST /api/v1/extractions`

```json
{
  "url": "https://example.com"
}
```

The URL host must be present in `DATAFLOW_ALLOWED_HOSTS`. Redirects are not followed. HTML responses return a page title and normalized text; JSON responses return parsed JSON data.

## Development

```bash
pytest
ruff check .
ruff format --check .
```

## Security notes and limitations

- Only collect from sources you own or are authorized to access, and respect their terms and rate limits.
- Host allowlisting is required. Do not expose this service as an unrestricted public URL-fetching proxy.
- Redirects are disabled to reduce redirect-based access to unintended hosts.
- The initial implementation is a learning/portfolio baseline, not a production-hardened crawler. DNS rebinding, distributed rate limiting, persistent job execution, and source-specific policies require further hardening before public deployment.
- No secrets should be committed to the repository.

## Roadmap

- Source registry and per-source extraction strategies.
- Persistent extraction history and job status.
- Queue-backed asynchronous jobs.
- Structured field mapping and validation.
- Observability, metrics, and integration tests.

## Author

[BarakatNizar](https://github.com/BarakatNizar)
