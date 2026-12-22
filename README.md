# JUST ENTERTAINMENT AI
Single-branch Instagram entertainment bot starter.

## Included
- FastAPI webhook backend and SQLite message history
- DM commands: /joke, /shayari, /riddle, /answer, /quiz, /truth, /dare, /fact, /motivate, /roast, /pickup, /caption, /quote, /coin, /dice, /8ball, /compliment, /help
- Optional OpenAI-compatible AI chat provider
- Admin login, bot pause/resume, human takeover, test chat and activity log
- Dockerfile, Render blueprint, CI workflow, tests and security guidance

## Run locally
1. Copy .env.example to .env and replace every default secret/password.
2. Install Python 3.11+: pip install -r requirements.txt
3. Start: uvicorn app.main:app --host 0.0.0.0 --port 8000
4. Open /admin and sign in with configured admin credentials.
5. Run tests: pytest

## Instagram
Requires an eligible Instagram professional account and Meta developer app, configured permissions and webhook subscriptions. Set Meta credentials as deployment secrets. Webhook URL: https://YOUR-HOST/webhooks/instagram. Meta approval may be required.

## Important limits
This is an expanded starter, not a fully production-certified platform. Scheduled publishing, media generation, Meta Insights analytics, multi-admin roles, billing and guaranteed 24/7 hosting are not implemented. Free hosting may sleep or impose quotas. AI usage may cost money. Use HTTPS, persistent storage, strong secrets, restrict admin access and review privacy/retention. Never commit .env or access tokens.


## Instagram media understanding
- Incoming image and story-mention attachments are passed to the configured vision-capable AI model for descriptions.
- Incoming voice/audio attachments are transcribed through the configured OpenAI-compatible transcription endpoint (`whisper-1`).
- Incoming video/Reel attachments are previewed in the admin media studio; FFmpeg extracts a representative frame for image understanding and audio for transcription.
- Admin inbox supports image, video and audio playback where Meta provides an accessible media URL.
- Media processing requires valid Meta webhook subscriptions/permissions and an AI provider supporting the configured vision and transcription endpoints. Story/reel events vary by Meta API access; this implementation processes media attachments delivered through messaging webhooks and does not scrape public stories or reels.
- Media URLs are stored as provided by Meta and may expire. Keep the admin panel private; do not share preview links.

## Admin features added
- Contact profiles with display names, private notes, tags, block and opt-out controls.
- Saved quick replies that admins can insert into the selected Instagram conversation.
- Keyword-based FAQ auto-replies that run before AI fallback.
- Admin audit history, setup checklist and readiness endpoint.
- Incoming STOP / UNSUBSCRIBE opt-out keywords and START / UNSTOP re-subscription keywords.
- Duplicate webhook event suppression, login throttling, browser-origin checks and bounded media downloads.

## Production readiness notes
The existing SQLite database is retained; new feature tables are created automatically on startup. Back up `data/just_entertainment.db` before deploying. Configure a strong `SECRET_KEY`, an admin password of at least 12 characters, Meta app secret, webhook verify token, Instagram access token/account ID and (optionally) an AI API key through the host's secret manager. `/health` is a liveness check and `/ready` reports production configuration readiness.

This project does not automate Meta App Review or grant permissions. Exact permissions and webhook fields depend on the Instagram account type, Meta app mode, product setup and review status. Meta messaging windows and applicable platform policies still apply. The media studio can only analyze attachments actually delivered by supported webhook events. Public account scraping, scheduled publishing, Reels publishing, post insights and guaranteed always-on hosting are not included.


## Continuous integration
GitHub Actions checks Python syntax and runs the automated test suite on pushes to `main` and pull requests targeting `main`.


CI uses a SHA-256-aware Git initialization step because this repository was created with Git's SHA-256 object format.


CI source tree verification step checks that application files are included in the checked out commit.
