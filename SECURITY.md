# Security policy
- Never commit .env, API keys, Meta tokens, passwords or personal data.
- Use a unique long SECRET_KEY and ADMIN_PASSWORD in deployment secrets.
- Put the app behind HTTPS; restrict dashboard access.
- Rotate credentials immediately if leaked.
- Store only message data needed for operation and define retention/deletion rules.
- Use official Meta APIs and approved permissions; do not automate spam, scraping, unsolicited bulk messages or bypass platform limits.
- Review the code and threat model before production deployment.

## Production boot requirements
- In `ENVIRONMENT=production`, application startup is refused unless `SECRET_KEY` is a private random value of at least 32 characters and `ADMIN_PASSWORD` is a private password of at least 12 characters. The example/default owner password is never accepted for production startup.
- `/health` is a liveness endpoint only. `/ready` additionally checks database availability and required Meta integration configuration; configure the required Meta values before treating the service as ready for Instagram operations.
- Admin, login and API responses are marked non-cacheable. Responses also include baseline browser security headers, and login POSTs reject cross-origin requests.
- The built-in login throttle is process-local and memory-bounded. Multi-instance production deployments must also configure shared rate limiting at their reverse proxy, gateway or edge provider.
- Keep HTTPS enabled end-to-end. The application does not manage certificates, network firewalls, backups or external edge rate limits.

## Webhook processing reliability
- Instagram webhook HMAC signatures are checked before durable event records are committed. The endpoint rejects oversized payloads and acknowledges only after persistence succeeds.
- The database-backed queue uses atomic leases, bounded retries and owner-only failed-job inspection/retry endpoints. All app instances must share the same durable database; ephemeral local storage is not suitable for production queue durability.
- Successfully processed payload bodies are erased immediately. Failed payloads are retained for owner retry and removed after the documented retention window. Local contact deletion and Meta's account-wide deletion callback purge associated queued records.
- Delivery to Meta itself remains an external side effect: a crash after Meta accepts a reply but before the local worker marks it complete can result in a duplicate reply on retry.

## Publishing worker safety
- Scheduled posts use atomic claims, a one-hour lease, bounded retry/backoff and stale-lease detection.
- Expired in-progress jobs are placed in failed/manual-review state, not automatically republished, to reduce duplicate-post risk after uncertain Meta responses. Owner retry should only be used after checking the Instagram account.

## Safepay webhook operations
- Safepay webhook bodies are streamed with a 1 MB limit and pending/processing work is capped at 5,000 records. At capacity the endpoint returns HTTP 503 with `Retry-After`.
- Processed payload bodies are erased after applying the subscription update; compact idempotency markers and failed-event payloads follow 90-day and 180-day retention windows respectively.
