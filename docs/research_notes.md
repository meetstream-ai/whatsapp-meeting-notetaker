# WhatsApp Notetaker for MeetStream: research notes

Date: 2026-12-01. Background for the design. No code written.

Labels: **[code]** read in local source. **[primary]** MeetStream docs, or Meta developer pages as returned by web search (not opened page by page). **[secondhand]** third-party pages. **[unconfirmed]** not verified.

## The request

Send meeting summaries, key decisions, discussion points and action items to a user's configured WhatsApp number after a meeting ends. Two sources: MeetStream meetings, and calls handled by MeetStream's WhatsApp calls bot. Deliver through the WhatsApp Business Cloud API. Reuse existing transcript and summary code, with no second pipeline. Build a working demo of both sources.

## MeetStream platform

- MeetStream gives no summary. Its MCP server page marks `get_bot_summary` as reserved and says to summarize the transcript with your own model [primary: https://docs.meetstream.ai/build-with-ai/meetstream-mcp-server].

### Failures, retention and events

- `get_transcript` returns `422` with a reason when a transcript run failed (for example a rejected provider key or a usage limit). Do not retry it; fix the cause and start a new run with `POST /api/v1/bots/{bot_id}/transcribe` [primary: https://docs.meetstream.ai/guides/help/changelog, 2026-11-18 entry].
- A silent meeting is reported with `audio.skipped` and `no_speech` [primary: changelog, 2026-11-01 entry].
- Recording media is kept permanently unless `recording_config.retention` is set. A timed setting deletes it that many hours after the call; artifact endpoints then return `404`, so a later retry cannot succeed [primary: https://docs.meetstream.ai/guides/features/usage-and-retention].
- Post-call webhooks go only to public addresses [primary: changelog, 2026-11-12 entry]. A local demo needs a tunnel.

### WhatsApp calls, Beta [primary: https://docs.meetstream.ai/navigation.md]

- Enabled per workspace. A number is paired under Integrations > WhatsApp.
- Uses the same `create_bot` endpoint, given a `call.whatsapp.com/voice|video/<token>` link or a `web.whatsapp.com/call/video/<token>/` link.
- Mixed audio and composite video. No per-participant audio, chat, intro messages or native captions.
- Transcription is post-call `deepgram` only.
- `everyone_left_timeout` is off by default. The bot leaves after call audio stops for `call_end_grace_seconds` (10 to 300, default 30).
- Where `whatsapp.account_id` and `call_end_grace_seconds` sit in the request JSON is **[unconfirmed]**: the create-bot reference did not show them.
- The docs describe joining from a link only. All 154 pages in the index were searched for "WhatsApp": nothing describes answering an incoming call, joining by invite or calendar joining. The scheduling guide's platform table does not list WhatsApp [primary].
- `whatsapp.account_id` is optional; without it MeetStream uses a healthy paired number. A search of `openapi.json` found neither `whatsapp.account_id` nor `call_end_grace_seconds`. Test both.
- WhatsApp calls accept no chat, intro message or image from the bot [primary: https://docs.meetstream.ai/navigation and the send-command reference].

If this Beta feature is the "existing WhatsApp calls bot", both sources can share one pipeline. Meta separately offers a "Cloud API Calling" product [primary: https://developers.facebook.com/documentation/business-messaging/whatsapp/calling], which is a different integration and was not evaluated.

### Webhooks [primary: https://docs.meetstream.ai/guides/webhooks/webhooks-and-events]

- Branch on `bot_event`, else `event`. `transcription.processed` means the transcript is ready; `transcription.failed` and `transcription.skipped` also exist.
- Workspace endpoints are signed: `X-MeetStream-Signature`, HMAC-SHA256 of the raw body. Per-bot `callback_url` deliveries are **not** signed.
- Post-call events are retried for about 2 hours 40 minutes. Duplicates happen; dedupe on `event_id`.
- Answer with 2xx, then process. This page gave 10 seconds; the workspace endpoints page says 5 seconds, with MeetStream waiting 5 to 30 seconds depending on the event [primary: https://docs.meetstream.ai/guides/webhooks/workspace-webhooks]. Plan for 5.
- Post-call events can arrive in any order; `bot.done` is the final one for a bot [primary: workspace endpoints page].
- `custom_attributes` set on a bot are included in its lifecycle and post-call events [primary: https://docs.meetstream.ai/guides/features/custom-attributes].

### Calendar auto-join [primary: https://docs.meetstream.ai/guides/features/scheduling-bots and https://docs.meetstream.ai/guides/calendar-integrations/google-calendar-oauth-setup]

- Google and Outlook calendars can be connected. `POST /api/v1/calendar/auto-schedule/enable` gives a bot to every synced event with a Zoom, Google Meet or Teams link that starts in the next 24 hours. WhatsApp call links are not covered.
- It includes declined events and events the user does not own. To choose events, keep auto-join off and schedule them one at a time.
- Bots are dispatched about 2 minutes before the start time, whether or not the user attends.
- Auto-join takes one `default_bot_config` and uses the account's first active API key.
- Calendar-scheduled and auto-joined bots record only. For a transcript, call `POST /api/v1/bots/{bot_id}/transcribe` after `audio.processed` or `bot.done`. A bot made with `create_bot` and `join_at` can transcribe during the meeting.
- A moved event moves its bot and a deleted event cancels it. A changed meeting link keeps the old link until the scheduled bot is patched.
- Google: the user brings their own OAuth app. While it is External and in Testing, refresh tokens expire after 7 days.
- Outlook: the user brings their own Microsoft app, which can accept work and personal accounts. Its client secret expires (up to 24 months) [primary: https://docs.meetstream.ai/guides/calendar-integrations/outlook-calendar-setup].
- Several Google and Outlook accounts can connect to one MeetStream account. Auto-join is one switch covering all of them with one default bot setting; no per-user switch is documented.
- One bot per meeting occurrence per MeetStream account, matched by link (ignoring query strings) and start time, so the same meeting on two connected calendars gets one bot [primary: Google guide; same behaviour for Outlook is inferred].
- Scheduling events one at a time (`POST /api/v1/calendar/schedule/{event_id}`) accepts `custom_attributes`, `deduplication_key` and `recording_config` per bot. Dedup keys are per MeetStream account. The dedup guide says two simultaneous first requests can create two bots; the changelog (2026-11-01) says they now create one [primary: https://docs.meetstream.ai/guides/features/deduplication-idempotency-keys].

### Which calendar a meeting came from

- The synced-events response has `calendar_id`, `ical_uid`, `meeting_url` and `bots`, but no account field; the scheduled-bots list has none either [primary: API reference pages]. Calendar calls accept `?provider=&account_id=`, so listing events per account should show whose calendar holds a bot's meeting [inferred; test in the demo].
- After a meeting, `get_participants` adds `calendar_email` to observed participants it can match by name to the invite; unmatched people get `null` [primary: https://docs.meetstream.ai/guides/features/calendar-emails-on-participants].

### Joining meetings that are not on a calendar

- Read AI has an "Auto-Join Unscheduled Meetings" setting for Google Meet and Zoom [secondhand, search summary of https://support.read.ai/hc/en-us/articles/10568150023059].
- MeetStream's Zoom app connection receives `meeting.started` to map meetings, but the page describes no automatic join [primary: https://docs.meetstream.ai/guides/app-integrations/zoom-oauth-meeting-bots]. No ready-made way was found in the pages checked.

## WhatsApp Business Cloud API

- Users must opt in before you send templates, and the opt-in must name the business and the purpose [primary: https://developers.facebook.com/documentation/business-messaging/whatsapp/about-the-platform]. A number typed into a settings page may not meet this.
- A utility template must be non-promotional, and requested by or specific to the user, or essential. Promotional content moves it to marketing [primary: https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/template-categorization and https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/utility-templates/utility-templates.md].
- Templates need approval before use. A 24-hour customer service window opens when the user messages or calls the business, and resets with each new one. Free-form messages work only inside it; outside it only templates can be sent [primary, search summary: https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/send-messages].
- Tapping a quick-reply button sends the business a message [primary: https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/components.md]. That this opens the window is an inference from these two pages. Verify it in the demo.
- Template body limit is 1,024 characters; footers 60; a utility template can carry a document header; up to 10 quick-reply buttons [primary: the components page and https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/utility-templates/utility-templates.md].
- The size limit of a single free-form text message (often given as 4,096 characters) is [unconfirmed].
- Template variables cannot contain newlines, tabs or more than four spaces in a row (error 132007) [secondhand: https://help.webexconnect.io/docs/templates-whatsapp, https://www.conferbot.com/errors/whatsapp].
- Utility templates inside the 24-hour window may be billed since 2026-10-01; sources disagree on wording [secondhand: https://blueticks.co/blog/whatsapp-business-api-pricing-2026, https://blog.peppercloud.com/whatsapp-api-pricing-everything-you-need-to-know/]. Check Meta's rate card.
- Webhooks: a GET handshake with a verify token, and POSTs signed in `X-Hub-Signature-256` with the app secret [secondhand: https://messagebot.in/blog/whatsapp-webhooks-explained/].
- Delivery is asynchronous. A `failed` status with 131026 means the recipient cannot receive; do not retry [secondhand: https://docs.ycloud.com/reference/whatsapp-errors].
- Test numbers exist; a limit of 5 recipients is **[unconfirmed]**.
- A number already used in the regular WhatsApp app generally cannot also serve as a Cloud API number [unconfirmed]. Plan for two numbers (bot pairing and sending) until checked.

## How popular notetakers deliver on WhatsApp

- Fireflies has a built-in WhatsApp integration for Business and Enterprise plans [primary vendor pages: https://guide.fireflies.ai/articles/5315069570-How+to+Integrate+WhatsApp+with+Fireflies and https://fireflies.ai/integrations/collaboration/whatsapp]. Each message has an overview, detailed notes, action items and a link to the full recap. The pages do not say whether notes are shortened or whether templates are used.
- Setup: the user enters a number, receives a six-digit code over WhatsApp (expires in 5 minutes), gives explicit consent and can send a sample note. Each configuration has its own number; teammates can use different numbers unless an admin controls it for the workspace.
- Searches found no built-in WhatsApp delivery for Read AI, Otter or Fathom [unconfirmed: absence in search results only].
- That sending a confirmation code from this app needs an authentication template is [unconfirmed].

## How popular notetakers handle joining, teams and numbers (search summaries, 2026-12-01)

- **Which meetings to join.** Fireflies offers: every calendar meeting with a link, only meetings I host, only meetings with teammates, or only when invited by email; rules can override per meeting; auto-join can be off [primary vendor: https://guide.fireflies.ai/articles/5074225515-fix-fireflies-auto-join-settings]. Otter can join only meetings the user turns on [secondhand search summary].
- **WhatsApp calls.** No popular notetaker found sends a bot into a WhatsApp call. Fireflies says it does not join WhatsApp calls and works from recordings [primary vendor: https://fireflies.ai/blog/how-to-record-whatsapp-calls/]; others use desktop audio capture or recorder hardware [secondhand: https://www.notta.ai/en/explore/list/ai-note-takers-slack-huddles-whatsapp-calls]. MeetStream's link-join Beta has no common pattern to copy.
- **Teams.** Fireflies separates who is sent the recap (only me; me and teammates; everyone on the invite; host only) from who may open it; admins set team defaults or let each member choose [primary vendor: https://guide.fireflies.ai/articles/7339665361].
- **Confirming a number.** Fireflies sends a six-digit code over WhatsApp. Meta offers authentication templates with a copy-code button and a set expiry; forwarding them is blocked [primary: https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/authentication-templates/copy-code-button-authentication-templates/]. Alternative not taken from a notetaker: the user sends a code from the app to the notetaker's number; WhatsApp then shows which number sent it, and the message also opens the 24-hour window [inferred from the window rules above].

## Author's decisions (2026-12-01)

- Build a new notetaker with all new code. MeetStream provides bots, calendar and transcripts. One pipeline for both sources. This replaces the first request's "reuse existing transcript and summarization infrastructure" for code; the MeetStream platform is still reused.
- Not chosen: extending an earlier email notetaker; a new notetaker that copies selected parts. Reason: a simple, standalone WhatsApp notetaker for MeetStream.
- Use calendar integration so the bot joins meetings automatically.
- MeetStream provides a transcript and no summary by default, so the app writes the notes.
- The AI service that writes the notes is chosen by supplying its API key.
- Notes are a general record of the meeting, not tailored to a recipient.
- An empty or failed transcript produces an error message.
- Retries: temporary failures are retried with growing gaps for a set period (24 hours proposed), then an error is sent; failures that cannot be fixed get the error at once. The author first asked to retry until the notes arrive, then chose this.
- Not chosen: retrying temporary failures with no time limit; retrying every failure until it works. The author has not said why.
- Delivery can be set up for an individual or a team; each person sets up their own number.
- The author asked to take reference from popular notetakers for long notes, then chose: full notes as chat messages, sent automatically inside the 24-hour window, otherwise a "notes ready" template whose button releases them. This changes the earlier goal of no manual step.
- Not chosen: a short message with a link to a web page (the Fireflies pattern); a template with a PDF attached. The author has not said why.
- Errors that cannot be sent because WhatsApp is down are an accepted risk.
- Taking reference from other notetakers, the author accepted: each user picks "all meetings with a link" or "only meetings I host", with the app scheduling each meeting itself; WhatsApp call links are sent to the notetaker's number; recipients are "only me" or "me and teammates who attended"; a number is confirmed by the user sending a code from the app to the notetaker's number.

- Stack: Python, FastAPI and SQLite in one process. Not chosen: Python with PostgreSQL; TypeScript with PostgreSQL.

- Webhooks: one signed workspace endpoint. Not chosen: a secret address per bot; treating events only as a prompt to re-check MeetStream.
- MeetStream sends no webhook when a calendar event is added or changed; the event catalog only has bot events [primary: https://docs.meetstream.ai/guides/webhooks/webhooks-and-events]. The synced-events response has no organizer field; a `raw` map may carry the provider's event [unconfirmed].

- Remaining choices: poll each account's events every 5 minutes and book through the calendar schedule endpoint, with any meeting link sent to the notetaker's number as a fallback (not chosen: auto-join plus cancelling; creating bots directly with `join_at`); 48-hour MeetStream retention, notes kept at most 7 days, no transcripts stored; OpenAI, Anthropic and Gemini with encrypted user keys. Marked in the draft for review.

- Checked against other notetakers (search summaries, 2026-12-02):
  - Late or unscheduled meetings: calendar sync plus a paste-a-link "send notetaker" action is the common pattern [vendor pages: https://practifisuccess.zendesk.com/hc/en-us/articles/14132097467279, https://feedback.clickup.com/ai-notetaker/p/allow-ad-hoc-meetings-with-ai-notetaker]. Booking choice kept.
  - Retention: Fireflies lets users set deletion periods per format [https://guide.fireflies.ai/articles/3598930706]; Otter and Fathom reportedly keep data until deleted [secondhand blogs]. Kept short limits because this app has no meeting library.
  - AI providers: bring-your-own-key notetakers commonly offer OpenAI, Anthropic, Gemini and OpenAI-compatible endpoints such as OpenRouter or Ollama [secondhand: https://meetily.ai/pro/, https://anarlog.so/blog/ai-meeting-notes-without-bot/]. Added an OpenAI-compatible option.

## Open trade-offs

1. **Proving a number belongs to the user.** Without proof, meeting content can go to a stranger.
2. **Callback security.** Signed workspace endpoint, or a per-bot secret URL as an earlier email notetaker does.
3. **Partial or repeated sends.** If several WhatsApp messages make up one meeting's notes, a retry after a partial failure could repeat some of them.
