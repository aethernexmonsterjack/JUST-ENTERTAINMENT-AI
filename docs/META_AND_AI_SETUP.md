# Meta and AI integration setup / verification

This guide is for the current application code on the `main` branch. Keep every key and access token in the hosting provider's secret manager. **Never send tokens, app secrets, or API keys in chat, screenshots, issues, or commits.**

## 1. Meta: supported integration mode

The current bot is wired for **Instagram Graph API with Facebook Login and a linked Facebook Page**. It expects a Professional Instagram account (Business or Creator) linked to a Facebook Page, and uses a Page access token for operational messaging and Page-backed Graph API requests.

Meta also has a newer **Instagram Login** flow. That flow uses `graph.instagram.com` and `instagram_business_*` permissions. This repository does not implement that OAuth/token flow. Do not mix its permissions or tokens with the Facebook Login flow below. See the official [Instagram API collection](https://www.postman.com/meta/instagram/documentation/6yqw8pt/instagram-api) and [Instagram Login changelog](https://developers.facebook.com/docs/instagram/platform/instagram-api/changelog/).

### Create and configure the Meta app

1. Sign in to [Meta for Developers](https://developers.facebook.com/) and create a Business app for the organisation that owns/operates the service.
2. Add the Instagram Graph API / Facebook Login and Webhooks products appropriate to your app dashboard.
3. Use an Instagram **Professional** account. For this Facebook Login integration, link it to the Facebook Page that the app operator can manage.
4. In Meta Business Suite / Business Settings, make sure the operator has the Page tasks needed for the workflow. Instagram messaging requires a Page access token from a person who has the Page's `MESSAGING` task. The relevant Meta endpoint requirements also state that the app must be owned by a verified business for Instagram messaging conversations.
5. In Graph API Explorer, select your app and create a User access token with only the permissions required for the features you will use. Use `pages_show_list` to discover Pages and the linked Instagram account. Then call:
   ```http
   GET https://graph.facebook.com/v27.0/me/accounts?fields=id,name,access_token,tasks,instagram_business_account{id,username}
   ```
6. From the Page list, identify the Page linked to the intended Instagram Professional account. Keep its Page ID and Page access token private. Keep the Instagram Professional account ID separately.
7. Configure the production webhook callback as `https://YOUR-DOMAIN/webhooks/instagram`, use the same private verify token in the Meta dashboard and `META_VERIFY_TOKEN`, and subscribe the Instagram/Page webhook objects and fields used by this app. At minimum, verify the Page is subscribed to the `messages` field for DMs. Webhook delivery also depends on the app/user having the corresponding granted permissions and (for external users) Advanced Access / Live Mode.
8. Configure `PUBLIC_BASE_URL=https://YOUR-DOMAIN` and `APP_OPERATOR_NAME` / `PRIVACY_CONTACT_EMAIL` in the host's secret/config manager. Confirm these public HTTPS routes render with your actual operator/contact details:
   - Privacy Policy URL: `https://YOUR-DOMAIN/privacy`
   - Data Deletion Instructions URL: `https://YOUR-DOMAIN/data-deletion`
   - Meta Data Deletion Request Callback URL: `https://YOUR-DOMAIN/webhooks/meta/data-deletion`
   - The callback returns a unique status URL under `/deletion-status?code=...`.
9. In Meta App Dashboard → Settings → Basic / Data Deletion Requests, set the privacy policy URL and select the **Data Deletion Request Callback URL** option, then paste the callback URL above. The instructions URL can also be supplied in the app's Data Deletion Instructions field if Meta asks for it. Do not put the ordinary Instagram message webhook URL in the data deletion callback field.
10. Complete business verification, data handling questions, app settings, domains and contact details requested by Meta.

### Runtime environment variables

Set these values as hosting secrets (not in GitHub source files):

| Variable | Purpose |
|---|---|
| `META_APP_ID` | Meta App ID; allows live token debugging |
| `META_APP_SECRET` | Meta App Secret; also used to validate webhook signatures |
| `META_USER_ACCESS_TOKEN` | User token used only for linked-Page discovery and Page-task inspection |
| `META_PAGE_ID` | Facebook Page linked to the target Instagram Professional account |
| `META_PAGE_ACCESS_TOKEN` | Preferred operational token for messaging, publishing, comments and insights |
| `INSTAGRAM_ACCOUNT_ID` | Instagram Professional account ID returned by Meta |
| `META_VERIFY_TOKEN` | Private random string shared with Meta's webhook verification settings |
| `META_GRAPH_VERSION` | Graph API version, currently defaulted in this project |
| `META_API_HOST` | Use `graph.facebook.com` for this integration |

`META_ACCESS_TOKEN` remains supported as a legacy operational-token fallback. New setups should use `META_PAGE_ACCESS_TOKEN`. The optional User token and Page token have different jobs; do not put a Page token in `META_USER_ACCESS_TOKEN`.

After saving secrets and restarting/redeploying the service, sign in as an Admin or Owner and open **Live integration diagnostics → Check Meta connection**. The diagnostics:
- uses Meta's `debug_token` endpoint when App ID and App Secret are present;
- checks the configured Instagram ID is readable and matches the response;
- inspects granted token scopes and shows feature-specific missing permissions;
- optionally discovers Pages and Page tasks with `META_USER_ACCESS_TOKEN`;
- checks that `META_PAGE_ID` is linked to the configured Instagram ID;
- checks whether the Page's subscribed apps list includes the `messages` field;
- never displays, logs, or returns access token values.

A successful diagnostic is not proof of App Review approval, business verification, or a public webhook round trip. Meta makes those decisions in its dashboard.

### Permission map for this repository's Facebook Login flow

Request only permissions needed for features enabled in the app:

| Feature | Permissions / account requirement |
|---|---|
| Find Pages and linked IG profile | `pages_show_list`, `instagram_basic`; user must have Page access |
| Instagram DMs | `instagram_basic`, `instagram_manage_messages`, `pages_manage_metadata`; Page access token from a person with the `MESSAGING` Page task; app owned by a verified business |
| Publish images / Reels / Stories | `instagram_basic`, `instagram_content_publish`; Professional account; Stories are Business-only in this Facebook Login path |
| Read/reply to comments | `instagram_basic`, `instagram_manage_comments`; Page/webhook setup may also require `pages_manage_metadata` and `pages_read_engagement` |
| Account insights | `instagram_basic`, `instagram_manage_insights` |
| Page webhook subscription | `pages_manage_metadata` and the relevant object/field permission for the webhook data |

Meta may update endpoint requirements. Check the exact requirement for each requested endpoint in the current Meta documentation before submitting a permission for App Review.

### App Review preparation

App Review and Advanced Access cannot be automatically granted by code or by this repository. The app owner must submit the request from Meta's App Review dashboard. Prepare these items for each permission/feature:

- A reviewer-ready app with a stable public HTTPS URL, working login credentials for a test admin, privacy policy and data deletion instructions.
- A short screen recording that starts with login, demonstrates the exact user value, shows the relevant Instagram account/Page being connected, and exercises only the permission being requested.
- Clear written answers explaining why the permission is necessary, what data is read/written, how long it is retained, who can access it, and how a person can request deletion.
- Test account/Page/Instagram Professional account and test-user steps that Meta's reviewer can reproduce.
- Business Verification and the required app mode/Advanced Access status for external users.
- Separate permission requests and recordings for messaging, content publishing, comments and insights where those features are requested.

Do not request broad permissions "just in case". Do not use a personal consumer Instagram account for the Professional-account APIs. Do not claim that a webhook is live merely because the callback URL verifies: app mode, permission access level, Page subscription and the account's grant also control delivery.



### Meta user-data deletion callback behaviour

- Meta's signed-request callback verifies the HMAC-SHA256 signature with `META_APP_SECRET`, validates the algorithm and expiry, and never stores the raw app-scoped user ID (only its SHA-256 hash).
- This codebase currently stores Instagram-scoped conversation IDs but does not retain a mapping from Meta's Facebook app-scoped user ID to those IDs. To avoid a false assurance of selective deletion, the callback currently purges the **entire active local Meta-derived inbox/creator dataset** for this single-connected-Instagram-account deployment: local messages, contacts, media analysis records, scheduled posts, processed webhook-event records, audit events and app token-addressed media files. It returns the required confirmation code and public status URL.
- The callback does not delete Instagram/Meta copies, AI provider records, exported backups, hosting snapshots or independently stored billing/admin accounts. The operator must handle those systems under the applicable retention policy. If the app is extended to multiple customer Instagram accounts, implement a verified mapping between Meta app-scoped IDs and stored account/user IDs before using selective deletion.
- Meta Data Deletion URL settings are distinct from the Instagram messaging Webhook callback. Both need public HTTPS URLs.

## 2. AI provider: live API access

The project uses an OpenAI-compatible HTTP API. The default base URL is `https://api.openai.com/v1`. The key is separate from a ChatGPT subscription and API calls are billed to the API organisation/project that owns the key. Default models are `gpt-6-luna` for fallback chat, `gpt-transcribe` for audio transcription, and the configured `AI_IMAGE_MODEL` for image generation/editing.

1. Create an API project/key in the [OpenAI API platform](https://platform.openai.com/api-keys). Confirm API billing/credits and project model access.
2. Set `AI_API_KEY` in hosting secrets. Never expose it to the browser, commit it, or paste it into an issue/chat.
3. Set `AI_BASE_URL=https://api.openai.com/v1` for OpenAI. For a compatible third-party provider, use that provider's documented base URL.
4. Set `AI_MODEL` to a model ID enabled for the selected API project and compatible with `/chat/completions`. The app can use `auto` to discover models, but an explicit tested model is preferable for production. `AI_FALLBACK_MODEL` is used when automatic discovery is unavailable.
5. Set `AI_IMAGE_MODEL` to an image model enabled for that provider that supports `/images/generations` and base64 image output. Image editing also requires that model/provider to support `/images/edits`.
6. Configure `AI_MODEL=auto` (or a specific model ID returned by your provider) and `AI_FALLBACK_MODEL=gpt-6-luna`. The app resolves `auto` against the provider's available model list; it does not send the literal word `auto` to the completion endpoint. GPT-6 Chat Completions requests use the model-compatible `reasoning_effort` and `max_completion_tokens` parameters. The model must actually be enabled for the API project.
7. Configure `AI_TRANSCRIPTION_MODEL=gpt-transcribe` for inbound audio transcription. You may override it with another model supported by your provider's `/audio/transcriptions` endpoint. The former default `whisper-1` is deprecated and scheduled for shutdown on 26 February 2027; do not use it for a new setup.
8. Configure `AI_IMAGE_MODEL` to an image model enabled for your API project. This application expects the provider's `/images/generations` and `/images/edits` endpoints to return base64 image output. OpenAI GPT Image model access may require API Organization Verification, separate from ChatGPT subscription access.
9. Restart/redeploy the application after changing secrets. In **Live integration diagnostics**, run the specific checks:
   - **Verify AI text API**: one small live `/chat/completions` request using the selected model.
   - **Test vision + transcription (billable)**: a small synthetic PNG is sent to the configured vision model and a one-second silent WAV is sent to `/audio/transcriptions`. No personal Instagram media is used in this test.
   - **Test image generation (billable)**: one low-quality 1024×1024 generation request.
   - **Test image editing (billable)**: one synthetic PNG reference is sent to `/images/edits`.
   - All billable diagnostic endpoints also enforce `confirm_cost: true` on the server; a browser confirmation dialog alone is not treated as authorization.
   Each chargeable test asks for explicit confirmation first. The dashboard reports status, model, request ID and token/output metadata without exposing the API key.

The diagnostics deliberately do not assume that a model appearing in `GET /models` means it supports every endpoint. Each actual request verifies the route and response format the app uses. If a provider returns 401, check the key; 403, check project permissions, billing, region and any image-specific Organization Verification; 404, check base URL/model/endpoint; 429, check quota, spend limits and rate limits. Use the request ID when contacting provider support, but never share the API key.

## 3. What code diagnostics cannot certify

- They cannot create a Meta Business/app, link a Page, mint credentials without an authorised Meta user, verify a business, pass App Review, or turn on Advanced Access.
- They cannot guarantee live webhook delivery to external users without the app being correctly configured in Meta and a real test event.
- They cannot verify your private AI key until it has been saved to the running host. Automated CI intentionally uses fake provider responses and does not need or expose live secrets.
- They cannot guarantee model availability, billing balance or rate limits remain unchanged later. Re-run the checks after rotating keys, changing models or changing app permissions.
