# Security Policy

## Supported deployment

DataFlow is designed for authenticated, workspace-scoped operation. It is not an unrestricted URL-fetching proxy. The recommended team deployment uses PostgreSQL, Redis, Celery workers, TLS termination, private service networking, and explicit source allowlists.

## Reporting a vulnerability

Do not publish secrets, private URLs, customer data, or exploit details in a public issue. Open a private GitHub security advisory for this repository where available. Otherwise, contact the repository owner privately before public disclosure.

## Security controls

- Workspace data is scoped by membership and role authorization on the API layer.
- Passwords are stored using Argon2 hashes.
- Session tokens are random, stored as SHA-256 digests, and issued using HttpOnly, SameSite cookies.
- API keys are high-entropy secrets; only their SHA-256 digests and prefixes are stored. Keys have explicit scopes, optional expiry, last-use tracking, and revocation.
- Failed sign-ins are throttled by account and client IP, with lockout state persisted in the configured database.
- Extraction requests are capped per workspace per minute using an atomic database-backed window shared across API replicas.
- State-changing cookie-authenticated requests validate their Origin against the configured dashboard origins or same-host origin.
- Production mode requires Secure cookies and explicit trusted dashboard origins.
- Hostnames are normalized and allowlisted exactly. HTTPS on port 443 is enforced; URL credentials and redirects are rejected.
- All resolved addresses are checked and non-global addresses are rejected. The same validated addresses are pinned in the HTTP connector, preventing a second DNS lookup from resolving to a different address.
- Outbound HTTP requests do not inherit ambient proxy environment settings.
- Response bodies and extraction concurrency are bounded.
- Extraction URLs have common secret query parameters redacted before being persisted.
- API, dashboard, PostgreSQL, and Redis containers run with non-root service users where supported and use no-new-privileges.

## Security and operational boundaries

- DNS pinning protects against the common DNS rebinding/time-of-check/time-of-use gap. Infrastructure-level egress policies are still recommended, and no application-level validation substitutes for network isolation.
- Source allowlisting does not grant legal permission to collect data. Operators must respect site terms, privacy obligations, rate limits, and applicable law.
- A workspace administrator can create API keys. Treat them as credentials, rotate them if exposed, and grant only the required scopes.
- PostgreSQL and Redis must remain on private networks. The API should only be exposed through the dashboard reverse proxy or a separately protected API gateway.
- The current service does not provide MFA, email-based invitation flows, account recovery, or a full external identity-provider integration.
- PostgreSQL advisory locks serialize concurrent schema upgrades and first-workspace bootstrap across API replicas.
- Queue dispatch uses a transactional database outbox, lease-based retries, Celery late acknowledgement, and a persistent Redis broker. Source URLs are Fernet-encrypted in outbox records and queue payloads. Keep DATAFLOW_QUEUE_ENCRYPTION_KEY private, consistent across API and worker instances, and backed up; losing or changing it before draining pending work makes those payloads unreadable. Operators should monitor pending outbox events, queue depth, and worker availability.
- Database provider changes require an explicit data copy. The dataflow migrate-db command refuses non-empty targets and leaves the source intact; always take a verified backup and pause writes before cutover.
- Run a deployment-specific threat model, backup/restore test, and external security review before a public SaaS launch.

## Supported security configuration

For internet-facing deployments:

- DATAFLOW_ENVIRONMENT=production
- DATAFLOW_SECURE_COOKIES=true
- DATAFLOW_TRUSTED_ORIGINS set to the exact HTTPS dashboard origin.
- A unique dashboard bootstrap password of at least 24 characters.
- Unique, randomly generated PostgreSQL and Redis passwords.
- A separately generated Fernet queue encryption key, backed up securely and shared only by the API and worker services.
