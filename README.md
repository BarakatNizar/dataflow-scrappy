# DataFlow — Resilient Data Collection API

DataFlow is a Python API for collecting structured information from explicitly allowlisted HTTP sources. It provides a small extraction pipeline with input validation, bounded network timeouts, streaming response-size enforcement, retry handling, and normalized JSON/HTML results.

The initial version is intentionally a focused backend service, not a general-purpose crawler. Outbound requests are restricted to hosts configured by the operator.

## Initial scope

- FastAPI application with versioned extraction endpoints.
- JSON and HTML response handling.
- Allowlisted source hosts configured through environment variables.
- HTTPS-only URL validation, public-address resolution checks, and redirect disabling.
- Bounded request timeouts and retry handling for transient network failures.
- Streaming response-size enforcement.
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

Configure `DATAFLOW_ALLOWED_HOSTS` as a JSON array containing only source hostnames you control or are authorized to collect from:

```env
DATAFLOW_ALLOWED_HOSTS=["example.com","api.example.com"]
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
- Redirects are disabled, and the initial DNS resolution is checked for non-public addresses. The HTTP client performs its own connection resolution, so this is not a complete defense against DNS rebinding or time-of-check/time-of-use issues.
- The response body is streamed and capped, but production deployments should additionally enforce egress firewall rules and network-level destination restrictions.
- The initial implementation is a learning/portfolio baseline, not a production-hardened crawler. Persistent job execution, source-specific policies, distributed rate limiting, and operational observability remain future work.
- No secrets should be committed to the repository.

## Roadmap

- Source registry and per-source extraction strategies.
- Persistent extraction history and job status.
- Queue-backed asynchronous jobs.
- Structured field mapping and validation.
- Observability, metrics, and integration tests.

## Author

[BarakatNizar](https://github.com/BarakatNizar)
