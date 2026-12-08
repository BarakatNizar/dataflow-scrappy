# Security Policy

## Supported deployment

The current release is intended for a trusted, single-workspace deployment. It is not a multi-tenant service and must not be operated as a public arbitrary-URL fetcher.

## Reporting a vulnerability

Please do not publish secrets, private URLs, customer data, or exploit details in a public issue. Open a private security advisory for this repository where GitHub makes that feature available. Otherwise, contact the repository owner privately before disclosing the issue publicly.

## Security controls

- Authentication is required for dashboard and data API routes.
- Session tokens are random, stored as SHA-256 digests, and issued in HttpOnly, SameSite cookies.
- Production mode requires a long dashboard password and Secure cookies.
- Source hosts are explicitly allowlisted and checked for public DNS resolution.
- Only HTTPS on port 443 is accepted; redirects are not followed.
- Response bodies and extraction concurrency are bounded.
- API and dashboard containers use non-root runtime users.

## Known limitations

DNS is resolved once for validation and again by the HTTP client during connection. This leaves a DNS rebinding/time-of-check/time-of-use gap. Infrastructure-level egress controls are required for defense in depth.

The application currently has a single operator identity, synchronous extraction execution, in-process concurrency limiting, and SQLite persistence. These controls are not substitutes for multi-tenant authorization, distributed rate limiting, durable workers, managed database backups, or a full operational security review.
