# JUST ENTERTAINMENT AI
Single-branch Instagram entertainment bot starter.

## Included
- FastAPI webhook service and SQLite message history
- Entertainment commands: jokes, shayari, riddles, quiz and Truth-or-Dare
- Optional OpenAI-compatible AI provider
- Admin login, bot pause/resume, human takeover, test chat and activity log
- Docker deployment support

## Run locally
1. Copy .env.example to .env. Replace every default secret/password.
2. Install Python 3.11+: pip install -r requirements.txt
3. Start: uvicorn app.main:app --host 0.0.0.0 --port 8000
4. Open /admin and sign in with configured admin credentials.

## Instagram
Requires an eligible Instagram professional account and Meta developer app, configured permissions and webhook subscriptions. Set Meta credentials as deployment secrets. Webhook URL: https://YOUR-HOST/webhooks/instagram. Meta approval may be required.

## Hosting and security
AI API usage may cost money. Free hosting may sleep or impose quotas; 24/7 uptime is not guaranteed. Use HTTPS, persistent storage, strong secrets, restrict admin access, and review privacy/retention before production. Never commit .env or access tokens.
