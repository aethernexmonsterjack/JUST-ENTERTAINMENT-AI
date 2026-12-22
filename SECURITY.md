# Security policy
- Never commit .env, API keys, Meta tokens, passwords or personal data.
- Use a unique long SECRET_KEY and ADMIN_PASSWORD in deployment secrets.
- Put the app behind HTTPS; restrict dashboard access.
- Rotate credentials immediately if leaked.
- Store only message data needed for operation and define retention/deletion rules.
- Use official Meta APIs and approved permissions; do not automate spam, scraping, unsolicited bulk messages or bypass platform limits.
- Review the code and threat model before production deployment.
