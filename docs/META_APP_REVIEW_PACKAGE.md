# Meta App Review submission pack

This package is for the repository's current **Facebook Login + linked Facebook Page** integration. It is a preparation aid, not an App Review submission and not a statement that Meta has approved any permission.

## App description (draft)

**JUST ENTERTAINMENT AI** is an administrator-operated assistant for one connected Instagram Professional account. It lets the account owner receive Instagram Direct messages in a private dashboard, draft or send replies, pause automation, manage opt-outs and conversation notes, schedule eligible Instagram content, moderate comments, and view account/content insights where the corresponding access has been granted.

The connected business controls the Instagram account and authorises the app. The dashboard is restricted to named administrators. The app does not scrape public Instagram accounts, discover non-connected users, or send messages to people who have not initiated/allowed a conversation. All messaging remains subject to Meta's messaging windows and policies.

## Request only what the app demonstrably uses

| Permission | Request when | Purpose statement for review |
|---|---|---|
| `instagram_basic` | Always for the connected Professional account | Identify the Instagram Professional account linked to the Page and read the basic account/media fields required by the dashboard. |
| `instagram_manage_messages` | When requesting Instagram DM support | Receive and respond to conversations initiated by people with the connected Professional account, using the private admin inbox and configured assistant. |
| `pages_manage_metadata` | When subscribing the Page to messaging/webhook fields | Subscribe the connected Facebook Page to the webhook fields needed to receive Instagram messaging events. |
| `pages_show_list` | When the integration needs to discover the user's Pages | Let the authorised Page administrator choose the Page that is linked to the Instagram Professional account. |
| `instagram_content_publish` | When requesting publishing | Publish only images, Reels, Stories or carousels that the account administrator explicitly schedules from the creator dashboard. |
| `instagram_manage_comments` | When requesting comment moderation | Read comments on the connected account's media and send administrator-written replies to those comments. |
| `instagram_manage_insights` | When requesting insights | Display account and media metrics for the connected Professional account so its administrator can assess performance. |
| `pages_read_engagement` | Only if a specific Page endpoint/feature in the submitted flow requires it | Read the Page engagement fields required by that exact Page API call. Do not request it solely because another integration requests it. |

Meta's current Instagram Messaging Page Conversations documentation lists a Page access token requested by a person who has the Page's `MESSAGING` task, plus `instagram_basic`, `instagram_manage_messages` and `pages_manage_metadata`; it also says the app must be owned by a verified business. Verify the requirements again for each Graph API endpoint and version before submission.

Do not request Messenger permissions for a feature that only sends Instagram messages. Do not add broad permissions such as `business_management` or advertising permissions unless the app adds a real endpoint that requires them.

## Before recording

1. Use a dedicated test Meta app, test Facebook Page and Instagram **Professional** account (Business or Creator) linked together. The person authorising the app must have the Page tasks needed for the feature being tested; for Instagram messaging, verify `MESSAGING`.
2. Complete Meta Business Verification and connect the app to the verified business if the requested permission requires it. If the product will connect assets owned by other businesses as a Tech Provider, review Meta's separate Tech Provider verification requirements; Business Verification and Tech Provider verification are not interchangeable with App Review.
3. Add the public URLs shown in the dashboard's **Connection & setup checklist** to the Meta App Dashboard:
   - `/privacy` as Privacy Policy URL.
   - `/data-deletion` as Data Deletion Instructions URL (where requested).
   - `/webhooks/meta/data-deletion` as the Data Deletion Request Callback URL.
4. Configure `APP_OPERATOR_NAME`, `PRIVACY_CONTACT_EMAIL`, `PUBLIC_BASE_URL`, `META_APP_ID`, `META_APP_SECRET`, Page/User tokens, IDs and the webhook verify token in the host's secret manager. Never put tokens into screen recordings, reviewer notes, source files or this document.
5. In the dashboard run **Check Meta connection**. Resolve invalid tokens, app-ID mismatch, missing permissions, an incorrect Page/Instagram link, missing `MESSAGING` task, or a missing Page `messages` webhook subscription before recording.
6. Confirm the app is in the correct app mode/access level for the intended reviewers and test users. Keep test data synthetic and avoid showing real people's private DMs or unnecessary personal information.

## Screen-recording storyboard

Create separate recordings for each permission or permission group that Meta asks you to review. Show the app dashboard and the exact user benefit; do not only show a successful API response.

### A. Instagram Messaging (`instagram_basic`, `instagram_manage_messages`, `pages_manage_metadata`)

1. Start at the private JUST ENTERTAINMENT AI admin login and sign in with the review-only admin account.
2. Show the **Connection & setup checklist** and the successful **Check Meta connection** result. Keep all token/key values hidden.
3. Show that the selected Facebook Page is linked to the intended Instagram Professional account and that the Page subscription includes the `messages` webhook field.
4. From a separate Meta/Instagram test user, send a new DM to the connected test Instagram account. Show the incoming message arriving in the dashboard inbox.
5. Show the admin reading the conversation, then sending a short admin-written reply. If demonstrating AI automation, clearly show the configured bot being enabled and a safe test question receiving a reply.
6. Show the per-contact auto-reply switch or opt-out control, then demonstrate that automation stops when the contact opts out or an admin turns it off.
7. Explain that the app only processes conversations delivered by Meta's messaging webhook and obeys Meta messaging windows and platform policies.

### B. Content publishing (`instagram_content_publish`)

1. Open the Creator/Publishing section as the connected account administrator.
2. Select a test image or Reel URL that Meta can fetch publicly, enter a short caption and schedule/publish it.
3. Show the item in the publishing queue and the resulting media permalink/status after Meta accepts the publish operation.
4. For Stories, use an eligible Instagram Business test account and show the Story-specific flow only if the submitted permission supports it.
5. Explain that only an administrator-selected/scheduled item is published; creator suggestions and AI drafts are not auto-posted.

### C. Comment management (`instagram_manage_comments`)

1. Show a test post on the connected Professional account with a test-user comment.
2. Refresh the dashboard comments panel and show that same comment.
3. Enter and send an administrator-written reply; show the resulting comment thread on Instagram.
4. Explain that the feature is limited to comments on the connected account's media.

### D. Insights (`instagram_manage_insights`)

1. Open the account insights panel and show the requested account-level metrics.
2. Open one recent media item and show the media-level insights fields actually used.
3. Explain how the connected account administrator uses those metrics to understand reach/engagement.

## Reviewer instructions (draft)

- App URL: `https://YOUR-DOMAIN/admin`
- Reviewer login: create a dedicated temporary **Viewer** or least-privilege test account. Supply credentials only through Meta's secure App Review submission fields, never through public documentation or GitHub.
- Test Facebook Page: `TEST_PAGE_NAME` / `TEST_PAGE_ID`
- Linked Instagram Professional account: `@TEST_INSTAGRAM_USERNAME` / `TEST_IG_ID`
- Test user: `TESTER_USERNAME`
- Start with the feature-specific screen recording and follow the numbered steps above. The Meta app and connected Page/Instagram account must be accessible to the reviewer.
- If a feature needs a real incoming event, send a test DM/comment from the listed test user and refresh the dashboard. Do not use a personal production customer's data.

Replace every placeholder before submission. Never place real passwords, access tokens, App Secret, API keys or one-time codes in this Markdown file.

## Data use and retention answers (draft; confirm before submitting)

- **Data received:** Instagram-scoped sender IDs, message content, message/event identifiers and timestamps, supported attachment URLs, comment text/IDs and account/media insights needed by the enabled features.
- **Purpose:** Display and manage the connected account's conversations, send permitted replies, support administrator-managed content publishing/comment replies, and show account/media insights.
- **Access:** Named administrators, restricted by the dashboard's role-based access controls.
- **Storage:** Application database and persistent media storage selected by the operator. Message/contact records persist until deleted under the configured retention/deletion workflow. Voice uploads have a configurable retention period (default 30 days).
- **AI processing:** When AI is enabled, the operator-selected message/context or administrator-selected media may be sent to the configured AI provider. Configure and disclose the actual provider, retention settings and contractual terms before submission.
- **User controls:** Administrators can pause automation, block/opt-out individual contacts and delete local contact records. Meta's signed deletion callback currently performs a conservative purge of the local Meta-derived dataset because the app does not retain a mapping from Meta App-Scoped IDs to the local Instagram-scoped contacts.
- **Deletion limits:** The active app database purge does not delete copies retained by Meta/Instagram, the AI provider, separately exported backups or hosting snapshots. Document the actual operator process for those copies before submitting.

Do not claim that the app deletes data from Meta or an AI provider unless you have separately implemented and verified those provider-specific deletion operations.

## Final submission checklist

- [ ] Correct Business app and verified business connected.
- [ ] Facebook Page and Instagram Professional account linked and testable.
- [ ] Page operator has the required Page tasks; `MESSAGING` for Instagram DM tests.
- [ ] Only required permissions requested.
- [ ] Live diagnostics show valid token, right Page/account, granted scopes and required webhook fields.
- [ ] Webhook callback verifies and receives a real test event.
- [ ] Privacy Policy, Data Deletion Instructions and Data Deletion Callback URLs are public HTTPS and have real operator/contact details.
- [ ] Screen recording for every requested permission/feature.
- [ ] Reviewer instructions and secure test credentials are complete.
- [ ] Data handling questions accurately describe actual storage, AI processors, retention and deletion.
- [ ] App Review submission has been manually submitted and its actual decision recorded. Passing local tests does not grant Advanced Access or Live status.
