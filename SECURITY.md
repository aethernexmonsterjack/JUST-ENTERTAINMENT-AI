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
- Instagram webhook HMAC signatures are checked before queueing event work, and oversized payloads are rejected.
- The webhook endpoint acknowledges valid envelopes before running media/AI/reply processing in FastAPI background work. This work is still in-process and is not durable across a sudden host termination; use a persistent queue if lossless delivery is required.
