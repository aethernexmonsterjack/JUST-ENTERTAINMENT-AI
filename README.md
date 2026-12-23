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
5. Run tests: python -m pytest -q

## Instagram
Requires an eligible Instagram professional account and Meta developer app, configured permissions and webhook subscriptions. Set Meta credentials as deployment secrets. Webhook URL: https://YOUR-HOST/webhooks/instagram. Meta approval may be required.

## Important limits
This is an expanded starter, not a fully production-certified platform. Scheduled image/Reels publishing, Meta account insights, recent post listing, comment reading and comment replies are implemented, subject to account eligibility, API permissions and review. AI image generation and database-backed multi-admin roles are included. Safepay recurring checkout and signed webhook status tracking are included, but feature paywall/customer self-service are not; guaranteed 24/7 hosting depends on the selected host and plan. Free hosting may sleep or impose quotas. AI usage may cost money. Use HTTPS, persistent storage, strong secrets, restrict admin access and review privacy/retention. Never commit .env or access tokens.


## Instagram media understanding
- Incoming image and story-mention attachments are passed to the configured vision-capable AI model for descriptions.
- Incoming voice/audio attachments are transcribed through the configured OpenAI-compatible transcription endpoint (`AI_TRANSCRIPTION_MODEL`, default `gpt-transcribe`).
- Incoming video/Reel attachments are previewed in the admin media studio; FFmpeg extracts a representative frame for image understanding and audio for transcription.
- Admin inbox supports image, video and audio playback where Meta provides an accessible media URL.
- Media processing requires valid Meta webhook subscriptions/permissions and an AI provider supporting the configured vision and transcription endpoints. The legacy `whisper-1` model is scheduled for retirement on 26 February 2027; set `AI_TRANSCRIPTION_MODEL` to a supported current transcription model. Story/reel events vary by Meta API access; this implementation processes media attachments delivered through messaging webhooks and does not scrape public stories or reels.
- Media URLs are stored as provided by Meta and may expire. Keep the admin panel private; do not share preview links.

## Admin features added
- Contact profiles with display names, private notes, tags, block and opt-out controls.
- Saved quick replies that admins can insert into the selected Instagram conversation.
- Keyword-based FAQ auto-replies that run before AI fallback.
- Admin audit history, setup checklist and readiness endpoint.
- Incoming STOP / UNSUBSCRIBE opt-out keywords and START / UNSTOP re-subscription keywords.
- Duplicate webhook event suppression, login throttling, browser-origin checks and bounded media downloads.

## Production readiness notes
The existing SQLite database is retained; new feature tables are created automatically on startup. Back up `data/just_entertainment.db` before deploying. Configure a strong `SECRET_KEY`, admin password, `META_APP_ID`, `META_APP_SECRET`, `META_PAGE_ID`, `META_PAGE_ACCESS_TOKEN`, `INSTAGRAM_ACCOUNT_ID` and `META_VERIFY_TOKEN` through the host's secret manager. Add `META_USER_ACCESS_TOKEN` to enable linked-Page discovery. Keep all credentials out of GitHub and chat. `/health` is a liveness check and `/ready` reports production configuration readiness.

This project does not automate Meta Business Verification, App Review, Advanced Access or grant permissions. It now includes owner-triggered live diagnostics at `/api/diagnostics/meta/check`, which debug the token, inspect granted scopes, check the linked Instagram profile/Page, discover Page tasks (with a User token), and inspect Page webhook subscriptions. App Review decisions and Live mode remain manual. Public `/privacy` and `/data-deletion` pages are included; configure `APP_OPERATOR_NAME` and `PRIVACY_CONTACT_EMAIL` before submitting their URLs to Meta. Meta messaging windows and applicable platform policies still apply. The media studio can only analyze attachments actually delivered by supported webhook events. Public account scraping and guaranteed always-on hosting are not included. Carousel and Story publishing are included; carousels support up to 10 image/video items and Story publishing is restricted to eligible Instagram Business accounts. The publishing worker only runs while this service is online; a sleeping free host may miss schedules.


## Continuous integration
GitHub Actions checks Python syntax and runs the automated test suite on pushes to `main` and pull requests targeting `main`.


CI uses SHA-256-compatible checkout and runs compile checks plus `python -m pytest -q`.


CI source tree verification step checks that application files are included in the checked out commit.


## Creator tools
- Schedule image posts, Reels, Stories and carousels (2–10 image/video items) from publicly reachable HTTPS media URLs. Stories require an eligible Instagram Business account. The scheduler creates Meta media containers, waits for processing and then calls the publish endpoint.
- The publishing studio reads Meta's current rolling publishing quota before publishing and refuses a publish when Meta reports no remaining quota. Carousel publishing counts as one published post under Meta's documented quota.
- View account insights and recent media; inspect comments and reply to them from the admin panel.
- Use the matching Meta professional-account integration, token type and approved permissions. The default Graph API host is graph.facebook.com and Graph API version is configurable (default v27.0).
- This repository supports Facebook Login + linked Page tokens only: `instagram_basic`; `instagram_manage_messages` + `pages_manage_metadata` for DMs; `instagram_content_publish` for publishing; `instagram_manage_comments` for comments; `instagram_manage_insights` for insights; and `pages_show_list` / `pages_read_engagement` for Page discovery and related Page features where required. The Page token must come from a person with the Page's `MESSAGING` task for Instagram messaging, and Meta says the app must be owned by a verified business for that conversation API. Request Advanced Access/App Review for the permissions needed by external users. The newer Instagram Login flow uses `graph.instagram.com` and `instagram_business_*` permissions and is not wired into this codebase.
- Meta must be able to fetch media URLs without login or private-network access. Keep the source URL available until publishing completes.


The publishing implementation currently uses simple public-URL media fetching, so media must be reachable without authentication and remain available until Meta finishes processing. Carousel parent requests use the child-container IDs in Meta's documented comma-separated format. Story publishing is not supported for Creator accounts under the current guide.


## AI Creator Assistant
The admin-only Creator Assistant uses the configured AI provider to draft three caption alternatives, grouped hashtag suggestions, short-form Reel scripts, Story frames and a 7-day content calendar. Generated text is a draft for an admin to review/edit; it is not automatically posted. This feature requires `AI_API_KEY` and a chat-completions compatible model.


## Adaptive chat personality
- Replies adapt automatically to context: short for quick banter, normal for everyday chat, and longer when the user asks for detail or needs a thoughtful response.
- The assistant mirrors the user's language and language mix, avoids recycled lines, and adjusts its tone to the selected personality.
- Emoji and Unicode symbol use is mood-aware and optional. The built-in style examples include cute, affectionate, flirty, dark, aesthetic and playful emoji groups; emojis are varied rather than forced into every message.
- Adult-coded flirt emojis are permitted only in appropriate consensual adult-to-adult contexts. Sexual replies remain non-graphic, and the assistant must not sexualize minors or people whose age is unclear.
- Personality inspirations are broad original archetypes, not copied character dialogue or catchphrases.
- EmojiDB can be used as a reference for discovering Unicode emoji and symbol ideas; the runtime does not depend on scraping or calling that website.


## Context-aware Instagram message reactions
- Admin inbox supports reacting to an individual incoming DM and removing the bot's reaction. Reactions are tied to the exact Meta message ID.
- Optional automatic reactions are deliberately selective: clear laughter, thanks, affectionate compliments, congratulations and surprise cues only. Questions, help requests, conflict, distress and ambiguous messages are skipped.
- Incoming reaction/unreaction webhooks update stored reaction state when Meta sends the event. Successful sends are recorded locally because Meta does not echo the professional account's own reactions.
- Uses the Instagram Send API react/unreact sender actions. An eligible professional account, valid token and approved messaging permissions are required.

## Per-contact reply timing and free local chat memory
- Reply delays are OFF by default. Admins can enable a delay for individual conversations only, with a configurable minimum/maximum from 0–120 seconds. Contacts without the per-chat toggle continue on the normal fast path; the global bot pause, human takeover, block and opt-out controls still take precedence.
- The admin inbox stores a persistent per-contact memory note in the existing local database. Add preferences, conversation context and boundaries in the contact's Long-term chat memory field; it is included in AI context, while private admin notes are not.
- AI conversation context now includes up to the latest 60 stored messages plus the saved memory note. This uses the existing SQLite database and does not require a separate paid memory service. Keep the database on persistent storage and back it up; deleting the database removes this local history.
- Reply timing is a natural pacing feature, not a guarantee of human presence. Respect Instagram messaging windows and recipient preferences.


## Inbox forwarding and unread tracking
- Each contact can override the global AI personality independently, or inherit the global default. The selection is saved with contact preferences and is applied when generating automated replies.

- Conversation list entries show the count of incoming messages newer than that contact's saved read position. Opening a conversation marks the current thread read in the local admin inbox.
- Admins can forward a message's text to another Instagram user ID through the supported send-message API. A note can be added. Forwarding sends a clearly attributed new text message; it does not preserve the original sender identity or transfer media as native attachments.
- Forward delivery still depends on Meta permissions, an eligible recipient, and the applicable messaging window. A successful dashboard action is only reported after Meta accepts the send request.

## Inbox message organization
- Admins can pin or save individual incoming and outgoing messages in the local inbox. These flags persist in the app database and remain visible when the conversation is reopened.
- Pin/save are local admin organization tools; they do not change or delete the original Instagram DM. Instagram's messaging API does not expose general-purpose edit/delete-for-everyone controls for arbitrary sent DMs, so the dashboard does not pretend those actions succeeded.

## Chat typing, emoji and stickers
- Instagram bot replies send best-effort typing_on / typing_off sender actions around AI generation and any configured per-contact reply delay. Whether recipients see the indicator depends on Meta account and API support.
- Admin inbox includes an animated local typing preview and best-effort remote typing actions while the admin composes a reply. Typing events are ephemeral and are not stored as chat messages.
- Emoji picker includes grouped faces, love, gestures and aesthetic emoji; choosing one inserts it into the message composer.
- Built-in text-sticker packs provide quick expressive sticker-style messages. Admins can also send a publicly reachable HTTPS image/GIF URL as an image attachment; actual animation and rendering depend on Instagram/Meta media support and URL compatibility.
- Built-in packs need no paid third-party sticker service.


## Per-contact bot switch
- Each Instagram contact has an independent Auto-replies ON switch in the admin inbox. Turning it off stops automated replies and automatic reactions for that contact only; manual admin replies remain available.
- The switch defaults ON for existing and new contacts. Global bot pause, human takeover, block and opt-out controls still take precedence.


## Admin voice-note recording
- The admin inbox can record a voice note in the browser, preview it locally, and send it as an Instagram audio attachment.
- Uploads are restricted to supported audio MIME types and a 20 MB maximum; recording automatically stops after two minutes. The admin route requires a valid session and same-origin browser request checks.
- When FFmpeg is installed, browser audio is normalized to mono MP3 before sending; if conversion is unavailable, the validated original format is retained. Conversion does not guarantee Meta acceptance.
- Voice files are stored under `MEDIA_UPLOAD_DIR` (default `./data/uploads`) and exposed through unguessable 128-bit media tokens so Meta can fetch them without an admin login. Keep this directory on persistent storage and protect it from public directory listing.
- Set `PUBLIC_BASE_URL` to the externally reachable HTTPS origin behind a reverse proxy or custom domain; when blank, the app derives the URL from the incoming request. The app must be reachable over public HTTPS for Meta to fetch a recorded voice note. Meta may reject particular codecs, recipients or sends outside the allowed messaging window; successful delivery is only shown after Meta accepts the request. Browser microphone permission and a secure context are required.
- Configure a persistent Railway volume or equivalent and set `MEDIA_UPLOAD_DIR` to a path on that volume before using recorded voice notes in production. This feature does not bypass Meta permissions or guarantee transcription of outbound audio.


## Independent per-contact reaction automation
- Each contact has a separate `Automatic emoji reactions ON` switch. Turning it off prevents automatic reactions for that contact while leaving AI auto-replies untouched. The setting defaults ON for existing and new contacts; global bot pause, human takeover, block and opt-out still override it.


## Voice media retention and transcription
- Uploaded admin voice-note files are automatically cleaned once per day. The default retention is 30 days and only app-generated token-named audio files with supported extensions are eligible; unrelated files and symlinks are left untouched.
- Set `MEDIA_RETENTION_DAYS=0` to disable automatic cleanup, or choose another positive number of days. Keep the upload directory on persistent storage; deleted files cannot be restored by the app.
- Admins can also trigger the same cleanup using the authenticated `POST /api/media/cleanup` endpoint. The response reports deleted file count and bytes.
- Incoming voice transcription now sends the actual detected audio MIME type and matching filename extension to the transcription provider instead of labeling every upload as generic binary data. Provider support and Meta's media URL availability still apply.


## Full conversation archive search and backup
- The inbox includes an archive search endpoint that searches message text, Instagram user IDs, contact display names and tags across stored conversations, not only the currently loaded page.
- Search is admin-session protected, limited to 2–200 characters and at most 100 results. SQL wildcard characters in user input are escaped.
- Use the inbox's Export full backup link to download a JSON snapshot of contacts, private notes, memory summaries, message history, media metadata, quick replies, FAQs, scheduled posts and audit events.
- The export intentionally excludes API credentials and session secrets. It contains private conversation data; encrypt it at rest and store it securely. The matching Import backup workflow supports schema-v1 merge and is described in the next section; imported scheduled posts are paused for manual review.


## Full archive restore / merge
- Admin dashboard now offers an Import backup control beside Export full backup. It accepts the schema-v1 JSON export, with a 10 MB request limit and bounded collection sizes.
- Import merges contact settings and conversation data; messages with an already-known external Meta message ID are skipped. Existing contact profiles are updated from the backup.
- Quick replies, FAQs and media metadata are deduplicated where matching records exist. Imported scheduled posts are always marked `paused_import`; review and reschedule them manually to avoid surprise publishing.
- Credentials, settings and session secrets are never imported. Use a trusted backup only: it contains private messages, memory summaries, contact notes and tags. Restore is admin-session protected and same-origin checked.


## Bulk contact operations
Authenticated admins can apply one operation to up to 100 selected contact IDs with `POST /api/contacts/bulk`. Supported actions: `bot_on`, `bot_off`, `reactions_on`, `reactions_off`, `delay_on`, `delay_off`, `block`, `unblock`, `opt_out`, `allow_messages`, `add_tag`, and `remove_tag`. Requests are validated as a complete batch: if any contact ID is missing, no contacts are changed. Duplicate IDs are collapsed, tag lists are capped, and each operation is recorded in the audit log. This endpoint changes local contact settings; it does not send Instagram messages.

Admins can also batch-pin or batch-save up to 100 messages with `POST /api/messages/bulk/flags`, supplying `message_ids` and one or both boolean fields (`pinned`, `saved`). Duplicate IDs are collapsed; the complete batch is validated before changes are committed; missing IDs cause a no-change response. This is a local inbox operation and does not call Instagram.


## Bulk contact manager UI
The Inbox sidebar includes a multi-select contact manager. Filter visible conversations by unread, blocked, opted-out, bot-disabled or tagged status, select individual contacts or all visible results, then apply the existing batch actions (bot/reaction/delay switches, block/unblock, opt-out/allow, add/remove tag). The selection is capped by the backend's 100-contact batch limit. Changes are local settings only and are confirmed before submission; no Instagram DM is sent.


The conversation view also supports selecting up to 100 messages and applying Pin, Unpin, Save or Unsave in one confirmed batch. These actions update only local inbox organization flags; they do not edit or delete Instagram messages.


## Smart inbox priority and snooze
- Each contact can be marked Low, Normal, High or Urgent priority.
- Snooze a conversation for 24 hours or unsnooze it manually; the deadline is stored in the local database.
- Inbox filters include High priority, Urgent and currently Snoozed conversations. Priority and snooze state appear on conversation rows.
- Snooze is an inbox organization feature only; it does not send a message, block a user, or change Meta delivery permissions. Existing contacts are migrated with Normal priority and no snooze deadline.


## Saved inbox views and advanced bulk triage
- Save up to 30 named inbox views in the browser, including the current conversation search and inbox filter. Views are local to that browser and do not sync between devices or admins.
- Bulk contact manager can set Low, Normal, High or Urgent priority for up to 100 contacts, snooze selected conversations for 24 hours, or unsnooze them in one confirmed batch.
- These bulk triage operations update local inbox metadata only; they do not send DMs or change Instagram permissions.

- Bulk contact manager also supports Mark as read and Mark as unread. Mark-as-unread resets the local read cursor, so incoming messages appear in the unread filter again; it does not alter Instagram message state.


## Follow-up reminders
- Admins can set or clear a date/time reminder on each contact.
- Inbox rows display reminder deadlines and provide due-now and overdue filters.
- The Follow-up Center groups reminders into due (within the last 24 hours), overdue (more than 24 hours late), upcoming and all-active views.
- Open a conversation directly from the queue, mark a reminder complete, or snooze it for 24 hours. Every change is recorded in the admin audit log.
- Reminder timestamps are stored in the database and included in archive backup/restore.
- Reminders are internal admin workflow metadata; they do not automatically send Instagram messages, email or push notifications.


## Multi-admin accounts and roles
- The environment-configured ADMIN_USERNAME / ADMIN_PASSWORD remains the break-glass owner account.
- Owners can add database-backed Admin, Operator and Viewer accounts from the Admin Accounts & Roles panel.
- Account passwords use salted PBKDF2-SHA256 hashes. Disabled accounts and password/role/status changes revoke active sessions.
- Admin and Owner roles can manage bot settings, contacts, FAQs, quick replies and publishing. Operators can work the inbox, send/reply/react, use follow-ups and generate content/images. Viewers have read-only dashboard and inbox access.
- Only an Owner can create, edit or delete admin accounts. The environment owner account cannot be removed by dashboard actions.

## AI image generation
- The Image Generation Studio calls the configured OpenAI-compatible `/images/generations` endpoint using AI_API_KEY and AI_IMAGE_MODEL.
- Images are saved as token-addressed files in MEDIA_UPLOAD_DIR and displayed in the admin gallery. Admins can delete saved generated assets; Operators can generate and reuse them.
- Set AI_IMAGE_MODEL to a model supported by the configured provider (default: `gpt-image-2.6-flare`). This local-storage flow requires base64 image output; hosted-URL-only provider responses are not accepted.
- Set PUBLIC_BASE_URL to the app's public HTTPS origin and use persistent storage. Without a public HTTPS origin, previews work in the dashboard but Meta cannot fetch the images for publishing.
- Image generation and reference-image editing may incur provider usage charges. Reference edits create a new asset and never overwrite the uploaded source.


## Safepay recurring billing (Pakistan-friendly gateway)
- The owner-only Billing & Subscriptions panel creates hosted Safepay subscription checkout sessions. The buyer is redirected to Safepay; the email entered in the panel is saved locally as the merchant's customer reference.
- First create an active recurring plan in the Safepay Sandbox or Live Dashboard → Subscriptions → Plans. Put its `plan_...` token in `SAFEPAY_PLAN_ID`; plan pricing/currency/interval are managed in Safepay, not sent by this application at checkout.
- Configure `SAFEPAY_HOST`, `SAFEPAY_CHECKOUT_HOST`, `SAFEPAY_ENV`, `SAFEPAY_SECRET_KEY`, `SAFEPAY_WEBHOOK_SECRET`, `SAFEPAY_PLAN_ID` and a public HTTPS `PUBLIC_BASE_URL`. Optional `SAFEPAY_SUCCESS_URL` / `SAFEPAY_CANCEL_URL` values override the dashboard return paths.
- Sandbox defaults: `https://sandbox.api.getsafepay.com` for API and checkout, `SAFEPAY_ENV=sandbox`. Live: `SAFEPAY_HOST=https://api.getsafepay.com`, `SAFEPAY_CHECKOUT_HOST=https://getsafepay.com`, `SAFEPAY_ENV=production`. Live merchant and webhook secrets differ from sandbox; never mix them.
- Register `https://YOUR-HOST/webhooks/safepay` in Safepay Dashboard → Developers → Endpoints. Subscribe to `subscription.created`, `subscription.payment.succeeded`, `subscription.payment.failed`, and the cancellation event name offered by your dashboard (`subscription.canceled` or `subscription.cancelled`). The handler also records paused, resumed and ended events.
- The webhook verifies `X-SFPY-SIGNATURE` over the exact raw request body using HMAC-SHA256, persists each event before returning HTTP 200, deduplicates provider event IDs, and processes status changes after acknowledgement. Only `subscription.payment.succeeded` activates a subscription; browser redirects and standalone `payment.succeeded` events never activate recurring billing.
- Failed background webhook processing is recorded with its error and can be retried by an Owner from the authenticated retry endpoint. Keep the database persistent and monitor failed webhook counts in Billing.
- The app caches Safepay auth tokens in-process for about one hour. For multi-instance deployments, move token caching to Redis as recommended by Safepay. Use one app instance until token caching is shared.
- This adds subscription checkout and status records; it does not yet impose a feature paywall or create separate public customer accounts. Subscription status is recorded for the owner to integrate with a commercial access model. Cancellation is handled from Safepay's merchant/customer subscription management; signed webhook events update local status.



## AI reference-image editing
- The Image Generation Studio now accepts a PNG, JPEG or WebP reference image (20 MB maximum) and a natural-language edit prompt.
- The server validates the uploaded bytes, sends the reference as the image-array multipart field to the configured provider's `/images/edits` endpoint, validates returned image bytes, then saves the result as a new gallery asset.
- The source image is never overwritten. The edited result uses the same gallery, delete, public-URL and post-planner workflow as generated images.
- Image editing depends on the selected model/provider supporting the OpenAI-compatible image-edit endpoint and base64 output; a normal chat-completions API key alone may not include image-edit access. Provider costs may apply.


## Meta and AI integration verification
- Meta integration setup and provider diagnostics: [docs/META_AND_AI_SETUP.md](docs/META_AND_AI_SETUP.md).
- Ready-to-adapt App Review permission explanations, reviewer instructions, screen-recording storyboard and data-use answers: [docs/META_APP_REVIEW_PACKAGE.md](docs/META_APP_REVIEW_PACKAGE.md). These are drafts; replace placeholders and submit through Meta's App Dashboard.
- Follow [docs/META_AND_AI_SETUP.md](docs/META_AND_AI_SETUP.md) for Meta app credentials, Page and User token setup, permission mapping, webhooks, App Review preparation, and AI provider configuration.
- The dashboard's **Live integration diagnostics** performs actual read-only Meta Graph checks and an actual low-token AI chat-completions check. The result never returns the secret values.
- The optional AI diagnostics can live-test chat completions, image understanding, audio transcription, image generation and reference-image editing. The vision/audio check uses a small synthetic image and a one-second silent WAV. Image generation/edit tests can incur provider charges; all billable tests require a separate dashboard confirmation.
- The project now prefers `META_PAGE_ACCESS_TOKEN` for all Graph API and Instagram messaging sends; `META_ACCESS_TOKEN` remains a backward-compatible fallback.
- Public privacy URLs: `/privacy` and `/data-deletion`. Configure `APP_OPERATOR_NAME` and `PRIVACY_CONTACT_EMAIL`. Admins can delete a contact's local database records from its contact controls; exported backups and Meta/Instagram copies are not deleted automatically.
- Meta's Facebook Login API requires a linked Page for the Instagram Professional account. Do not swap to the separate Instagram Login permission set without implementing that integration flow.



## Current OpenAI model compatibility
- The default OpenAI-compatible chat fallback is `gpt-6-luna`; automatic selection prefers it for short everyday messages and a stronger reasoning model for complex prompts when available from the configured provider.
- GPT-6 / o-series Chat Completions use `reasoning_effort` and `max_completion_tokens`; this app avoids deprecated `max_tokens` and unsupported sampling-temperature combinations for those model families. Other providers/models keep the conventional `temperature` + `max_tokens` request.
- The AI diagnostics test uses the same model-family-aware parameters as the live bot. The model appearing in `GET /models` is not considered enough: the actual Chat Completions request must succeed.

## Production startup and browser security
- Production startup now refuses to run with the default/example credentials, a `SECRET_KEY` shorter than 32 characters, an empty owner username, or an `ADMIN_PASSWORD` shorter than 12 characters. Set both secrets in the host's secret manager before deploying.
- `/health` reports process liveness only. `/ready` also checks the database and the Meta values needed for Instagram operations; a service can be alive but not yet integration-ready.
- Admin, login and API responses send `Cache-Control: no-store`; baseline browser security headers are applied to responses, and cross-origin login POSTs are rejected.
- Login throttling is local to one process. When running multiple instances, add shared edge/reverse-proxy rate limiting as described in [SECURITY.md](SECURITY.md).

## Durable Instagram webhook inbox
- Instagram webhook signatures are verified before the request is accepted. Payloads over 1 MB, malformed envelopes and batches above 200 messaging events are rejected.
- Each verified messaging event is persisted in `instagram_webhook_jobs` before Meta receives an HTTP 200 acknowledgement. Requests are streamed with a 1 MB cap, individual events are capped at 128 KB, and pending/processing backlog is capped at 5,000 jobs. A database-backed worker polls pending jobs and uses atomic expiring leases, so multiple app instances sharing the same database do not claim the same job concurrently.
- Transient failures retry with exponential backoff up to 8 attempts. Exhausted jobs remain in a failed state for owner inspection/retry via `GET /api/webhooks/instagram/queue` and `POST /api/webhooks/instagram/queue/{event_id}/retry`.
- Completed job payloads are cleared immediately; processed job metadata is retained for 90 days, and failed job payloads for up to 180 days. Contact-level and Meta-wide data deletion also remove matching queued events.
- Queue persistence requires a durable database shared by all application instances. The worker is in-process but the queue is database-backed, so work survives restarts; a separate worker service is not required for a single deployment. Outbound Meta sends cannot be made exactly-once across a crash between Meta accepting a message and the local acknowledgement; a retry in that narrow interval can cause a duplicate reply.

## Automated repository security maintenance
- GitHub CodeQL analyzes the Python backend and JavaScript dashboard on pushes, pull requests and a weekly schedule, using the extended security query suite.
- Dependabot checks Python dependencies and GitHub Actions references weekly and proposes update pull requests; review and test update PRs before merging.

## Scheduled publishing worker reliability
- Scheduled posts are claimed with an atomic database update and a one-hour lease, preventing multiple app instances sharing the database from publishing the same pending row concurrently.
- Temporary publish failures retry automatically up to five attempts with exponential backoff. The job then remains failed for owner review.
- A job left in `processing` after its worker lease expires is marked failed for manual review rather than blindly published again. Meta may have accepted the publish before the app crashed, so check the Instagram account before using `POST /api/publishing/posts/{post_id}/retry`.

## Versioned database schema upgrades
- Database tables are created from SQLAlchemy metadata and existing tables are upgraded through the versioned `schema_migrations` ledger.
- Migrations are idempotent: a revision is recorded only after its column/index changes succeed, and restarts skip recorded revisions. The runner upgrades legacy message, contact and scheduled-post columns while preserving existing rows.
- Keep a verified database backup before production upgrades. Use a durable database volume and do not run destructive schema changes against the only copy of production data.

## Durable Safepay webhook processing
- The signed webhook endpoint persists verified events before returning HTTP 200. A database-backed worker claims pending records with atomic five-minute leases and picks them up after application restarts.
- Transient processing errors retry up to eight times with exponential backoff. Exhausted events remain failed and can be requeued by the owner through the existing billing webhook retry endpoint.
- Successfully processed payload bodies are cleared. The queue does not activate a recurring subscription from a standalone one-time payment event; only a verified subscription lifecycle event matched to a local subscription can change its state.

## Safepay webhook queue limits and retention
- The signed endpoint streams up to 1 MB of request data and caps pending/processing events at 5,000. When full it returns HTTP 503 with `Retry-After: 30`, so the provider can retry instead of silently dropping the event.
- Processed event payloads are erased after applying the subscription update. Compact processed idempotency records are retained for 90 days; failed payloads are retained for owner retry for up to 180 days.


## Multi-provider AI chat routing
- Text replies can use separate optional keys for Google AI Studio, xAI Grok, Groq, NaraRouter, OpenRouter, Together AI, Hugging Face, Oxion AI, OpenAI and additional compatible providers.
- The router discovers enabled models from each provider's `/models` endpoint, chooses a fast model for short chat and a stronger model for complex prompts, then falls back to the next configured provider on timeouts, rate limits, quota errors or service failures.
- Failing providers enter a temporary exponential cooldown so repeated messages do not keep waiting on an unhealthy key. Provider priority and timeout/cooldown limits are configurable through Railway Variables.
- API keys must be set only in Railway's private Variables panel. Keep them out of GitHub, screenshots, logs and chat. Use `docs/MULTI_PROVIDER_AI.md` for the complete key-name and setup reference.
- This router handles text chat completions. Existing `AI_API_KEY` / `AI_BASE_URL` remain the compatibility route for image generation/editing, vision and audio transcription; those features need a provider that supports the matching endpoints.
