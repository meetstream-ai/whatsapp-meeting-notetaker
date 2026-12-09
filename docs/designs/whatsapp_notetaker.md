# WhatsApp Notetaker for MeetStream

*   **Author:** Thalha Ahamed
*   **Status:** Approved by author, awaiting review
*   **Date:** 2026-12-02

--------------------------------------------------------------------------------

## Overview

This is a new notetaker built for WhatsApp. A MeetStream bot attends the meeting
or call and MeetStream supplies the transcript. This app writes the notes
(summary, key decisions, discussion points and action items) and delivers them
through the WhatsApp Business Cloud API, to one person's WhatsApp number or to
the numbers of a team's members.

If a recipient has messaged or called the notetaker's number in the last 24
hours, the full notes arrive as chat messages without being asked for.
Otherwise the recipient gets a "notes ready" message and taps a button to
receive them.

> **Current scope:** only Zoom, Google Meet and Microsoft Teams. WhatsApp call
> links get no bot; calls moved to a separate project (see the update near the
> end). The WhatsApp-call goals and journeys below are kept as history.

Two sources were planned:

1.  **Zoom, Google Meet and Microsoft Teams meetings.** Meetings on a user's
    connected calendar get a bot automatically, following the user's choice of
    which meetings to join.
2.  **WhatsApp calls** handled by MeetStream's WhatsApp calls bot. The user sends
    the call link to the notetaker's WhatsApp number, and the app sends the bot.

The first deliverable is a working end-to-end demo of both sources.

## The Problem

A meeting transcript is long, and the person who needs the outcome has to go and
find it. The decisions and tasks should arrive where the user already reads
messages, soon after the call ends. Sending a bot to each meeting by hand is one
more step to forget, so the user wants it to join by itself, as Read AI does.
This is the need as stated by the author. How often notes go unread or bots are
forgotten today has not been measured.

WhatsApp adds limits that email does not:

*   A business may message a user first only with an approved template, and only
    after the user has opted in.
*   Free-form messages are allowed only within 24 hours after the user last
    messaged or called the business.
*   A template body is short (1,024 characters), while meeting notes are long and
    have many lines.

The limits and how well each one is verified are listed in the
[research notes](../research_notes.md).

## Goals

### Joining

*   A new notetaker with its own code in this project. MeetStream provides the
    meeting bots, the calendar connection and the transcripts.
*   Zoom, Google Meet and Teams meetings on a user's connected calendar get a
    bot with no action by the user.
*   Each user chooses which calendar meetings get a bot: all meetings with a
    link, or only meetings they host. Because MeetStream's auto-join is one
    switch for the whole account, the app schedules each meeting itself.
*   A WhatsApp call gets a bot when the user sends or forwards its link to the
    notetaker's WhatsApp number. That message also opens the 24-hour window.

### Notes

*   The app writes the notes from the transcript, because MeetStream provides a
    transcript and no summary by default.
*   The user chooses which AI service writes the notes by supplying that
    service's API key.
*   Each set of notes contains a summary, key decisions, discussion points and
    action items. A part with nothing to report says so.
*   Notes are a general record of the meeting, not tailored to the person who
    receives them.
*   Notes state only what was said. No invented owners, dates or decisions.
*   One pipeline turns transcripts from both sources into delivered notes.

### Recipients

*   Delivery can be set up for an individual or for a team. Each recipient sets
    up their own WhatsApp number.
*   Each user chooses who receives their meetings' notes: only themselves, or
    themselves and teammates who were in the meeting. Teammates are matched
    through the calendar invite, which does not always succeed. Nobody outside
    the team receives notes.
*   A number is confirmed when its owner sends a code shown in the app to the
    notetaker's WhatsApp number. That message proves the number is theirs and
    records their opt-in. A number receives notes only after this.

### Delivery

*   Full notes arrive in WhatsApp as chat messages, split into several if long,
    with no part cut off.
*   If the recipient has messaged or called the notetaker's number in the last 24
    hours, the full notes arrive with no manual step. Otherwise the recipient
    gets a "notes ready" message, and one tap on its button brings the full
    notes.
*   Each meeting's notes are delivered once to each recipient, even when
    MeetStream repeats an event, the button is tapped again or the app retries a
    step.
*   *Proposed target, to confirm:* when nothing fails, the notes or the "notes
    ready" message are sent within 5 minutes of the transcript being ready.

### Failures and security

*   Temporary failures are retried, with longer gaps each time, for a set period
    (proposed: 24 hours). When the period ends, the user gets an error message.
*   A failure that retrying cannot fix is not retried, and the user gets the
    error message at once. An empty or failed transcript produces an error
    message instead of notes.
*   The user can tell when notes could not be produced or delivered, and why,
    except while WhatsApp itself is unavailable.
*   Incoming webhooks from MeetStream and Meta are checked for authenticity, and
    secrets stay out of the code and logs.

## Non-Goals

*   Live notes or messages while the meeting is running.
*   Two-way chat or questions and answers about a meeting over WhatsApp. The
    button that releases waiting notes is not a chat.
*   Delivery by email, Slack or other channels.
*   Reporting errors by another route while WhatsApp itself is unavailable. The
    author accepts this risk.
*   Keeping or sharing audio or video recordings.
*   Changing MeetStream's own platform services.
*   Changing, or sharing code with, the earlier notetaker projects.
*   Production hosting and load beyond what the demo needs.

## Critical User Journeys (CUJs)

### CUJ 1: A calendar meeting, from start to notes

*   **Given**: The user has a confirmed, opted-in number, has messaged the
    notetaker's number in the last 24 hours, and has connected a calendar that
    holds a Zoom, Google Meet or Teams meeting.
*   **When**: The meeting takes place and its transcript becomes ready.
*   **Then**: A bot has joined without the user sending it, and the full notes
    with all four parts arrive on WhatsApp.

### CUJ 2: Notes when the user has been quiet

*   **Given**: The user has a confirmed, opted-in number and has not messaged or
    called the notetaker's number in the last 24 hours.
*   **When**: A meeting's notes are ready.
*   **Then**: The user receives a "notes ready" message, taps its button and
    receives the full notes.

### CUJ 3: Notes from a WhatsApp call

*   **Given**: The user has a confirmed, opted-in number and is in a WhatsApp
    call.
*   **When**: The user sends the call link to the notetaker's number, and later
    the call ends and the transcript is ready.
*   **Then**: A bot joins the call, and the full notes arrive as chat messages
    without a tap, provided they are ready within 24 hours of the user's
    message.

### CUJ 4: Team delivery

*   **Given**: A team is set up, a user has chosen to share notes with
    teammates, and teammates who attended have confirmed their numbers.
*   **When**: The notes for that user's meeting are ready.
*   **Then**: The user and each matched teammate who attended receive the same
    notes once.

### CUJ 5: Something fails

*   **Given**: A meeting or call has ended.
*   **When**: Getting the transcript, writing the notes or sending them fails.
*   **Then**: A temporary failure is retried without sending anything twice. If
    the failure cannot be fixed by retrying, or the retry period ends, the user
    gets an error message that says why.

## Technical Plan

*Being drafted. Decisions still open are marked.*

### Language and database

Python with FastAPI for the web server and SQLite as the database, all in one
process. The author chose this. It fits a single-server demo. It would have to
change if the app ran on several servers or took many simultaneous writes.

### Components

All of these are new code in this project.

*   **Setup web page.** Sign-in, connecting Google or Outlook calendars,
    choosing which meetings get a bot ("all with a link" or "only meetings I
    host"), choosing recipients ("only me" or "me and teammates who attended"),
    confirming a WhatsApp number, and entering the AI provider's API key.
*   **Scheduler.** Finds new events on each user's connected calendars and
    applies that user's rule. For each meeting to join it calls MeetStream's
    schedule endpoint with `custom_attributes` naming the user and a
    `deduplication_key` built from the event and its start time.
*   **MeetStream event receiver.** Accepts MeetStream's webhooks and replies
    within 5 seconds. When a calendar bot's audio is processed it asks MeetStream
    to transcribe. When a transcript is ready, or fails, it queues the next step.
*   **Notes writer.** Sends the transcript to the user's chosen AI provider and
    gets back the summary, key decisions, discussion points and action items.
*   **WhatsApp sender.** Sends the full notes as chat messages inside the 24-hour
    window, otherwise the "notes ready" template, and sends error messages.
*   **WhatsApp receiver.** Accepts Meta's webhooks: confirmation codes, call
    links, taps on the "notes ready" button and delivery statuses.
*   **Retry worker.** Retries temporary failures with growing gaps for up to 24
    hours, then sends the error message.
*   **Database.** Users, teams, numbers and opt-in, calendar rules, meetings and
    their bots, notes, and what has been sent to whom.

### Data flow

```
Calendar meeting                         WhatsApp call
      |                                        |
 Scheduler --schedule bot-->  MeetStream  <--create bot-- WhatsApp receiver
                                  |                       (user sent call link)
                     webhooks (audio ready, transcript ready, failed)
                                  v
                     MeetStream event receiver --> transcript
                                  v
                            Notes writer (user's AI provider)
                                  v
                 WhatsApp sender --> full notes, or "notes ready"
                                  ^
                 WhatsApp receiver (button tap) --+
```

### Verifying MeetStream's webhooks

One workspace webhook endpoint, registered in the MeetStream dashboard. The app
checks the `X-MeetStream-Signature` header, an HMAC-SHA256 of the raw request
body made with the workspace signing secret, and rejects any event that does
not match. It finds the user from the `custom_attributes` on the bot, and
ignores events for bots it did not create. Events are deduplicated on
`event_id`. The signing secret is kept in the app's environment, never in code
or logs. The author chose this. Its weakness is that one secret covers every bot
in the workspace.

The three decisions below were left to Claude by the author ("decide all"),
then checked against other notetakers at the author's request. They are marked
for the author's review.

### Finding and booking calendar meetings (Claude's choice, to review)

Every 5 minutes the scheduler reads each user's synced events from MeetStream
(`GET /api/v1/calendar/events`, one connected account at a time) and books each
meeting that fits the user's rule with `POST /api/v1/calendar/schedule/{event_id}`,
passing the user in `custom_attributes` and a `deduplication_key` made of the
event ID and start time. MeetStream then moves or cancels the bot when the event
changes. MeetStream's account-wide auto-join stays off.

*   Why: it never sends a bot to a meeting the user's rule excludes, and
    MeetStream tracks event changes. The cost is that a meeting created less than
    about 5 minutes before it starts may be joined late or missed.
*   Fallback for those meetings: the WhatsApp receiver accepts any Zoom, Google
    Meet or Teams link sent to the notetaker's number, not only WhatsApp call
    links, and creates a bot at once.
*   Other notetakers work the same way: calendar sync joins scheduled meetings,
    and a "send notetaker" action takes a pasted link for meetings not on the
    calendar or added too late (Practifi, and requested by ClickUp users).
*   Calendar-booked bots only record. When `audio.processed` arrives, the app
    calls `POST /api/v1/bots/{bot_id}/transcribe`: the MeetStream engine for
    Zoom, Google Meet and Teams, Deepgram for WhatsApp calls (required there).
*   "Only meetings I host" depends on the organizer appearing in the event's
    `raw` data. If the demo shows it does not, that option is removed and every
    meeting with a link is joined.

### Keeping data (Claude's choice, to review)

*   MeetStream recordings and transcripts: every bot is created with
    `recording_config.retention` set to 48 hours. That covers the 24-hour retry
    period with a margin, instead of MeetStream's default of keeping them
    permanently.
*   Transcripts are not stored in the app's database. The app fetches them from
    MeetStream when needed.
*   Written notes are stored until every recipient has received them, and for
    at most 7 days. A "notes ready" message not tapped within 7 days expires,
    and its notes are deleted. No reminder is sent.
*   What remains after that is the delivery record: meeting title, time,
    recipients and outcome, without notes content.
*   Other notetakers differ here on purpose. Fireflies, Otter and Fathom keep
    recordings and notes until deleted by default, because they offer a library
    of past meetings; Fireflies lets users set separate deletion periods for
    audio, transcript and summary. This app has no library (WhatsApp is where
    notes are kept), so it keeps only what delivery needs. If a library is
    added later, a per-user deletion period like Fireflies' would replace the
    7-day limit.

### AI providers (Claude's choice, to review)

*   OpenAI, Anthropic and Google Gemini, each called through its official
    Python library, plus any OpenAI-compatible endpoint (address and key), which
    covers services such as OpenRouter and Groq and local models through Ollama.
    Each user picks one and enters its API key. This matches the providers that
    bring-your-own-key notetakers such as Meetily, Hyprnote and Anarlog offer.
    A local endpoint must be reachable from the server.
*   The model name for each provider is a setting, not fixed in code.
*   The prompt asks for JSON with four fields (summary, key decisions,
    discussion points, action items) and instructs the model to use only what
    the transcript says. The app rejects a reply that does not match and retries
    it as a temporary failure.
*   Users' API keys are encrypted in the database with a key held in the app's
    environment, and are never shown back in full or written to logs.

## Alternatives Considered

Each reason is the weakness stated when the option was offered; the author
accepted these as their reasons.

### Where the code comes from

*   **Extend the `AgentMail + MeetStream` notetaker** with discussion points and
    WhatsApp delivery. This would reuse its MeetStream client, notes writer,
    send-once logic and polling for missed webhooks, and would meet the original
    request to avoid a second notetaker pipeline. Rejected by author: the
    reuse wording in the first request was not a firm requirement of the
    author's; the goal is a simple, standalone WhatsApp notetaker for
    MeetStream, not an extension of the email notetaker.
*   **A new notetaker that copies selected parts** of the earlier code. Rejected
    by author for the same reason, and because copies drift from the originals.

### Delivering long notes

*   **A short message with a link to the full notes on a web page** (the
    Fireflies pattern). Rejected by author: the page must be built
    and secured, and a leaked link exposes the meeting.
*   **A template with the full notes attached as a PDF.** Rejected by author:
    users must open a file on their phone.

### Retrying failures

*   **Retry temporary failures with no time limit.** Rejected by author:
    a fault that looks temporary but never clears, such as an AI
    account out of credit, would never be reported.
*   **Retry every failure until it works.** Rejected by author:
    silent meetings and unreachable numbers would retry forever, cost money and
    never report an error.

### Language and database

*   **Python with PostgreSQL**, and **TypeScript with PostgreSQL.** Rejected by
    author: both need a database server, which is more setup than
    a single-server demo needs.

### Verifying MeetStream's webhooks

*   **A secret webhook address for each bot.** Rejected by author:
    MeetStream does not sign these events, so safety depends on the
    address never appearing in logs.
*   **Treating each event only as a prompt to re-check MeetStream.** Rejected
    by author: an extra API call per event, and delays when the
    API is slow.

### Booking calendar meetings

*   **MeetStream's auto-join, cancelling bots that break the user's rule.**
    Rejected by Claude at the author's request: a missed cancellation sends a
    bot into a meeting the user did not want recorded, and auto-join covers
    every connected calendar.
*   **Creating bots directly with a join time.** Rejected by Claude at the
    author's request: MeetStream would no longer follow moved or cancelled
    meetings, so a missed change leaves a bot in the wrong place.

### Confirming numbers

*   **A six-digit code sent to the user over WhatsApp** (the Fireflies pattern).
    Rejected: it needs a Meta authentication template approved before the demo,
    while the user's own message proves the number and opens the 24-hour window.
    The author accepted this when approving the four answers.

## Detailed Implementation Plan

The work is built in three stages, smallest first, so a working demo exists
after Stage 1 and each later stage can be stopped at. Paths are relative to the
repository root. Choices made while writing this plan,
with no answer in earlier sections, are marked *(Claude's choice, to review)*.

### Stage 1: one user, meetings and calls sent by link

The owner's WhatsApp number is set in the environment. The owner sends any
Zoom, Google Meet, Teams or WhatsApp call link to the notetaker's number; a bot
joins; the notes come back on WhatsApp. One AI provider, set in the
environment. No web page and no calendar yet.

**End state:** both meeting sources (CUJ 2, CUJ 3, CUJ 5) work for the owner.

#### Files

*   `./pyproject.toml` *(new)*: project metadata and dependencies: `fastapi`,
    `uvicorn`, `httpx`, `pydantic-settings`, `cryptography`, `openai`,
    `anthropic`, `google-genai`, `jinja2`; test dependencies `pytest` and
    `respx`. Needed to install and run the app.
*   `./.env.example` *(new)*: every setting with an empty value and one-line
    description: `MEETSTREAM_API_KEY`, `MEETSTREAM_WEBHOOK_SECRET`,
    `META_ACCESS_TOKEN`, `META_PHONE_NUMBER_ID`, `META_APP_SECRET`,
    `META_VERIFY_TOKEN`, `PUBLIC_BASE_URL`, `DATABASE_PATH`, `ENCRYPTION_KEY`,
    `OWNER_WHATSAPP_NUMBER`, `AI_PROVIDER`, `AI_API_KEY`, `AI_MODEL`,
    `AI_BASE_URL`, `WHATSAPP_MESSAGE_LIMIT` (default 4000). Real values go in
    `.env`, which is never committed.
*   `./.gitignore` *(new)*: ignores `.env`, the SQLite file, `__pycache__` and
    virtual environments, so secrets and meeting data stay out of version
    control.
*   `./README.md` *(new)*: setup and demo steps: create the Meta app, WhatsApp
    Business account and number; submit the two templates (below); register
    the MeetStream workspace webhook and note its signing secret; check that
    WhatsApp calls (Beta) are enabled with a paired number and a Deepgram key;
    start a tunnel (for example ngrok) because MeetStream and Meta only call
    public addresses; fill `.env`; run the server.
*   `./app/__init__.py` *(new)*: marks the package.
*   `./app/config.py` *(new)*: loads the settings above from the environment
    and fails at start-up if a required one is missing. Secrets are never
    printed.
*   `./app/db.py` *(new)*: opens the SQLite file, creates tables on start-up,
    and holds every query. Stage 1 tables:
    *   `users`: id, WhatsApp number, `last_inbound_at` (when they last
        messaged the notetaker), opted-in time. Stage 1 has one row, the owner.
    *   `meetings`: id, user id, MeetStream `bot_id`, source (`link` or
        `calendar`), platform, title, start time, state, attempt count,
        `next_attempt_at`, first-failure time, last error.
    *   `notes`: meeting id, the four parts as JSON, `expires_at` (7 days).
    *   `deliveries`: meeting id, user id, state (`waiting_for_tap`, `sending`,
        `sent`, `failed`), number of message parts already sent, WhatsApp
        message ids, last error. One row per meeting and recipient.
    *   `processed_events`: MeetStream `event_id` and Meta message id, so a
        repeated event is ignored.
    Meeting states: `bot_requested` → `waiting_for_transcript` →
    `writing_notes` → `delivering` → `done`, or `failed`.
*   `./app/links.py` *(new)*: recognises a meeting link in message text and
    names its platform: WhatsApp call (`call.whatsapp.com/voice|video/…`,
    `web.whatsapp.com/call/video/…/`), Zoom (`zoom.us` and subdomains,
    `zoomgov.com`), Google Meet (`meet.google.com`), Teams (`teams.microsoft.com`,
    `teams.live.com`). Rejects site home pages, as MeetStream does.
*   `./app/meetstream.py` *(new)*: MeetStream API client using
    `Authorization: Token`. Stage 1 calls:
    *   `create_bot(link, user_id, meeting_id)`: sends `bot_name` "WhatsApp
        Notetaker", `custom_attributes` {`user_id`, `meeting_id`},
        `deduplication_key` = meeting id, `recording_config.retention`
        timed 48 hours, and the transcript provider: Deepgram for WhatsApp
        calls (required), the MeetStream engine otherwise. Sends an
        `Idempotency-Key` saved before the call, so retries cannot create two
        bots; accepts 200, 201 and 507 as success.
    *   `get_transcript(bot_id)`: returns speaker-labelled lines; a `422`
        means the run failed and is reported as permanent.
    *   `transcribe(bot_id, provider)`: used in Stage 3.
*   `./app/whatsapp.py` *(new)*: WhatsApp Cloud API client. `send_text(number,
    text)`, `send_template(number, name, parameters, button_payload)`, and
    `in_window(user)` (true when `last_inbound_at` is under 24 hours old).
    Maps Meta errors to temporary or permanent; code 131026 (cannot receive)
    and template errors are permanent.
*   `./app/notes.py` *(new)*: writes the notes.
    *   Prompt: the transcript, plus instructions to return JSON with
        `summary` (text), `key_decisions`, `discussion_points`, `action_items`
        (lists of strings), to use only what was said, to name an owner or date
        only if spoken, and to return an empty list when a part has nothing.
    *   Provider adapters: OpenAI, Anthropic, Gemini, and OpenAI-compatible
        (the OpenAI library with `AI_BASE_URL`). The model name comes from
        settings.
    *   Validation: a reply that is not valid JSON with these four keys is a
        temporary failure.
    *   Formatting: one WhatsApp text with a heading line (meeting title and
        time) and the four parts in bold section headings with bullet lines;
        an empty part reads "None recorded."
    *   Splitting: if the text exceeds `WHATSAPP_MESSAGE_LIMIT`, split at
        section boundaries, then at line boundaries, numbering parts "(1/3)".
*   `./app/pipeline.py` *(new)*: moves a meeting through its states. On
    `transcription.processed`: fetch the transcript; if it is empty, send the
    error message ("no speech was captured"); otherwise write the notes, store
    them, and create one delivery per recipient. On `transcription.failed`,
    `transcription.skipped`, `audio.skipped`, or a bot ending without joining
    (`bot.denied`, `bot.notallowed`, `bot.failed`, `bot.kicked`): send the
    error message with the reason. Each step is safe to repeat.
*   `./app/delivery.py` *(new)*: sends one delivery.
    *   Inside the 24-hour window: send the remaining message parts in order,
        saving the count after each one, so a retry continues where it
        stopped. *Known limit:* if the app stops after WhatsApp accepts a part
        but before the count is saved, that part is sent twice.
    *   Outside the window: send the `notes_ready` template once, with the
        meeting id as the button payload, and set `waiting_for_tap`.
    *   On a tap: send the full notes, which the tap allows because it opens
        the window.
    *   Error messages use free text inside the window and the `notes_error`
        template outside it.
*   `./app/retry.py` *(new)*: a loop started with the app that wakes every 30
    seconds, picks meetings and deliveries whose `next_attempt_at` has passed,
    and runs them again. Gaps: 1, 5, 15 and 30 minutes, then hourly. Once 24
    hours have passed since the first failure, or on a permanent failure, it
    sends the error message and marks the item `failed`. It also deletes notes
    past `expires_at`, keeping the delivery record.
*   `./app/routes/meetstream_webhook.py` *(new)*: `POST /webhooks/meetstream`.
    Checks `X-MeetStream-Signature` (HMAC-SHA256 of the raw body with
    `MEETSTREAM_WEBHOOK_SECRET`, constant-time compare), rejects mismatches
    with 401, ignores bots without our `custom_attributes`, ignores repeated
    `event_id`s, reads the event name from `bot_event` else `event`, records
    the event and answers 200 at once; the work runs in a background task.
*   `./app/routes/whatsapp_webhook.py` *(new)*: `GET /webhooks/whatsapp`
    answers Meta's verification with `META_VERIFY_TOKEN`. `POST` checks
    `X-Hub-Signature-256` with `META_APP_SECRET`, then for each item:
    *   a message from a number that is not a known user: ignored (Stage 1:
        anyone but the owner);
    *   any message from a user: updates `last_inbound_at`;
    *   text with a meeting link: creates the meeting and the bot, replies
        "Joining now";
    *   a `notes_ready` button tap: sends that meeting's notes;
    *   other text: replies with a short help message;
    *   a delivery status of `failed`: records the error on the delivery.
*   `./app/main.py` *(new)*: creates the FastAPI app, includes the routes,
    opens the database and starts the retry loop on start-up, and adds
    `GET /health`.
*   `./tests/test_links.py` *(new)*: each platform's link forms, home pages
    rejected, links inside longer text.
*   `./tests/test_notes.py` *(new)*: JSON validation, empty parts, formatting,
    splitting at the limit.
*   `./tests/test_meetstream_webhook.py` *(new)*: valid and invalid signatures,
    repeated events, unknown bots, `bot_event` versus `event`.
*   `./tests/test_whatsapp_webhook.py` *(new)*: verification handshake, Meta
    signature, link message creates a bot (MeetStream mocked with `respx`),
    button tap sends notes, strangers ignored.
*   `./tests/test_delivery.py` *(new)*: inside and outside the window, resuming
    after a partial send, tap twice sends once.
*   `./tests/test_retry.py` *(new)*: gap schedule, 24-hour cut-off, permanent
    failure sends the error at once, expired notes deleted.

#### WhatsApp templates (submitted in Meta's dashboard, not files)

*   `notes_ready` (utility): "Your notes for {{1}} on {{2}} are ready." with a
    quick-reply button "Send notes".
*   `notes_error` (utility): "Notes for {{1}} could not be produced because {{2}}. Reply here if you need help." (Meta refuses a variable at the end of a template.)

### Stage 2: several users and teams

Adds the settings web page, per-user AI keys, number confirmation and team
sharing.

**End state:** CUJ 4 (team delivery) and per-user settings work.

#### Files

*   `./app/db.py` *(changed)*: adds to `users` an encrypted AI key, provider,
    model, base address, `share_rule` (`only_me` or `me_and_teammates`),
    `team_id` and email; adds `teams` (id, name, invite code) and
    `confirm_codes` (code, user id, expiry 10 minutes, used flag) and
    `login_links` (token hash, user id, expiry 15 minutes).
*   `./app/crypto.py` *(new)*: encrypts and decrypts users' AI keys with
    Fernet and `ENCRYPTION_KEY`; the settings page shows only the last four
    characters.
*   `./app/routes/web.py` *(new)*: the settings pages.
    *   Sign-up: enter a WhatsApp number; the page shows a six-character code
        and a `wa.me` link that opens WhatsApp with the code filled in.
    *   Sign-in *(Claude's choice, to review)*: no passwords. The user sends
        "login" to the notetaker and receives a one-time link valid for 15
        minutes, which sets a signed session cookie.
    *   Settings: AI provider, model and key; share rule; create a team or
        join one with an invite code; leave a team.
*   `./app/templates/` *(new)*: `base.html`, `signup.html`, `settings.html`,
    `team.html`. Plain HTML forms rendered with Jinja; no front-end build.
*   `./app/routes/whatsapp_webhook.py` *(changed)*: a message containing a
    valid unused code confirms that number and records opt-in; "login" sends
    a sign-in link; the owner-only rule is replaced by "confirmed users only".
*   `./app/pipeline.py` *(changed)*: recipients. With `only_me`, the meeting's
    user. With `me_and_teammates`, also each teammate whose email matches a
    participant's `calendar_email` from `GET /bots/{bot_id}/get_participants`.
    Teammates' emails come from their connected calendar accounts, so a
    teammate must have connected a calendar (Stage 3) to be matched.
*   `./app/notes.py` *(changed)*: uses the meeting owner's provider and key.
*   `./app/config.py` *(changed)*: `OWNER_WHATSAPP_NUMBER` and the `AI_*`
    settings become optional defaults; adds `SESSION_SECRET`.
*   `./.env.example`, `./README.md` *(changed)*: new settings and sign-up
    steps.
*   `./tests/test_web.py` *(new)*: sign-up code flow, login link expiry and
    single use, key never shown in full, team join and leave.
*   `./tests/test_recipients.py` *(new)*: share rules, email matching, no one
    outside the team.

#### As built (2026-12-02)

*   `team.html` was folded into `settings.html`; `app/accounts.py` holds the
    sign-up codes and sign-in links.
*   A sign-in link opens a page with a button, so a link preview cannot use it.
*   The sign-up page does not ask for the number: whichever number sends the
    code is the one confirmed.
*   OpenAI-compatible addresses must be public `https://` addresses unless
    `ALLOW_PRIVATE_AI_URLS` is set, so users cannot make the server call
    machines on its own network.
*   AI services are called over their HTTP APIs with `httpx`, not their SDKs.

### Stage 3: calendar joining

Adds Google and Outlook calendars and the scheduler.

**End state:** CUJ 1 works.

#### Files

*   `./app/routes/calendar.py` *(new)*: "Connect Google" and "Connect Outlook"
    buttons. Runs the provider's OAuth sign-in with the app's own Google and
    Microsoft app credentials, then passes the refresh token to MeetStream's
    Create Calendar (Google) or Create Outlook Calendar endpoint. The exact
    request fields must be read from those API reference pages before coding.
    Stores provider and `account_id` (the account email) on the user. Adds a
    "Disconnect" button that calls Delete Calendar Connection.
*   `./app/meetstream.py` *(changed)*: adds `list_events(provider,
    account_id)`, `schedule_event(event_id, bot_config)` with
    `custom_attributes`, `deduplication_key` (event id plus start time) and
    the 48-hour retention, `unschedule_event`, `transcribe`, and the calendar
    connection calls.
*   `./app/scheduler.py` *(new)*: a loop every 5 minutes. For each connected
    account it lists events starting in the next 24 hours, skips events
    already booked, applies the user's `join_rule` (`all` or `hosted`), and
    books the rest. `hosted` compares the organizer in the event's `raw` data
    with the account email; if `raw` has no organizer, the option is hidden
    in settings.
*   `./app/pipeline.py` *(changed)*: calendar-booked bots only record, so on
    `audio.processed` it calls `transcribe` (Deepgram for WhatsApp, MeetStream
    engine otherwise) and moves to `waiting_for_transcript`.
*   `./app/db.py` *(changed)*: adds `calendar_accounts` (user id, provider,
    account email) and `join_rule` on `users`; meetings get the calendar
    event id.
*   `./app/config.py`, `./.env.example`, `./README.md` *(changed)*: Google and
    Microsoft app credentials and redirect addresses; how to create those
    apps; the 7-day Google testing-mode limit.
*   `./tests/test_scheduler.py` *(new)*: rules, skipping booked events, the
    deduplication key, the missing-organizer case.

#### As built (2026-12-02)

*   The events list carries each event's `account_id`, so whose calendar a
    meeting came from is known directly.
*   Calendar accounts are kept in `calendar_accounts`, one owner per account;
    another user cannot connect an account already connected. Teammates are
    matched against these accounts' emails.
*   Joining rules are `all` (skipping meetings the user declined), `hosted` and
    `off`. `hosted` skips events that do not say who organises them, rather than
    joining them.
*   A meeting already booked by another user of the MeetStream account (MeetStream
    allows one bot per meeting) is skipped; team sharing covers it.
*   Calendar bots report `transcription.skipped` because they are booked without
    a transcript; the app ignores it until it has asked for one.
*   Calendar meetings whose bot never reports back a day after the start are
    marked `cancelled`.

#### Found in live testing (2026-12-03)

*   MeetStream replaces the `custom_attributes` of calendar-booked bots with its
    own (`source: calendar_schedule_api`, event id, calendar id), so their events
    carry no `meeting_id`. The app finds those meetings by `bot_id`, which it
    stores when booking.
*   MeetStream can end a bot (`NotAllowed`, `Error`) without sending the final
    webhook. The retry loop asks for the status of bots quiet for 15 minutes and
    treats a final status as the matching event.
*   WhatsApp calls fail inside MeetStream. Each fresh pairing is Healthy until
    the first bot uses it; the bot then ends `Error` ("profile is not linked")
    or `NotAllowed` (`JoinTimeout` after about 5 minutes, not the documented 60),
    and the number turns Unhealthy while the phone still lists it as linked.
    Bots from MeetStream's own API Playground fail the same way, with one
    pairing and no older records. Before a WhatsApp bot, the app now reads
    `GET /whatsapp/accounts` (undocumented); with no healthy number it fails the
    meeting at once with a "re-link" message, otherwise it sends
    `whatsapp.account_id`. Parked until MeetStream fixes it.
*   **2026-12-03: WhatsApp calls moved to a separate project.** This repo now
    handles Zoom, Google Meet and Teams only; call links get no bot. The call
    code (link detection, Deepgram transcriber, number health check) is in this
    repo's history before that change.

### After Stage 3: features from other notetakers (2026-12-02)

From the [case study](../case_study.md): a recording notice in the meeting chat,
a "stop" command on WhatsApp, skipping one upcoming calendar meeting from the
settings page, attendees in the notes header, action items with owner and due
date, and notes in the meeting's language. The "stop" and "skip" commands, and
the meeting-language rule, are new behaviour not in the original goals.

### Not in any stage

*   Joining meetings that are not on a calendar without a link being sent.
*   Reporting errors while WhatsApp itself is down (accepted risk).
*   Production hosting; the demo runs locally behind a tunnel.

## Open Questions

### Joining

*   **Should meetings that are not on the calendar be joined too?** No
    ready-made way was found in the MeetStream pages checked.
*   **Google, Outlook or both?** MeetStream supports both at once. A Google
    sign-in app left in testing mode has to be reconnected every 7 days; an
    Outlook app's secret expires after at most 24 months.
*   **Does MeetStream's event data name the organizer?** "Only meetings I host"
    depends on it; to be checked in the demo.
*   **Is the WhatsApp calls bot ready on the workspace?** Assumed, not confirmed,
    to be MeetStream's Beta feature. It must be enabled for the workspace, with a
    number paired and a Deepgram key saved. Only the account holder can check.
*   **What does "a bot like WhatsApp Notetaker" cover?** The name shown in the
    meeting, or something more?

### Recipients

*   **How are members added to a team?** A meeting on two calendars connected
    to the same MeetStream account already gets only one bot.
*   **Can the app tell whose calendar a meeting came from?** It needs this to
    choose recipients. MeetStream's event and bot records name no calendar
    account. Listing events one account at a time should reveal it; to be tested.

### Delivery and failures

*   **Retry details:** is 24 hours the right period, how long are the gaps, and
    what happens after only some of the messages were sent?

### Demo

*   **Meta setup:** which app, business account and number are available, and can
    the two templates (notes ready, and error) be approved before the demo? Can the sending number differ from the number
    paired for calls?
*   **Demo acceptance:** what must be shown, by when, and what would make it the
    best option for WhatsApp, as the author wants?

--------------------------------------------------------------------------------

### Additional Resources

*   [Research notes](../research_notes.md): MeetStream
    documentation and WhatsApp rules, each labelled by how well it is verified.

--------------------------------------------------------------------------------

<!-- Provenance: Indicates initial structural drafting via EGM. -->

*Drafted with EGM*
