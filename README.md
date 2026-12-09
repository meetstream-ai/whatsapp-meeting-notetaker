<div align="center">

<a href="https://www.whatsapp.com/business"><img src="docs/assets/whatsapp-logo.svg" alt="WhatsApp logo" height="64"></a>
&nbsp;&nbsp;&nbsp;<img src="docs/assets/times.svg" alt="×" height="24">&nbsp;&nbsp;&nbsp;
<a href="https://meetstream.ai"><img src="docs/assets/meetstream-logo.png" alt="MeetStream logo" height="64"></a>

# WhatsApp Meeting Notetaker with MeetStream

**Send a meeting link on WhatsApp. A bot joins the call and sends you the notes on WhatsApp.**

[![CI](https://github.com/meetstream-ai/whatsapp-meeting-notetaker/actions/workflows/ci.yml/badge.svg)](https://github.com/meetstream-ai/whatsapp-meeting-notetaker/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)](#quickstart)
[![WhatsApp Cloud API](https://img.shields.io/badge/chat-WhatsApp-25D366?logo=whatsapp&logoColor=white)](https://developers.facebook.com/docs/whatsapp/cloud-api)
[![MeetStream](https://img.shields.io/badge/meetings-MeetStream-FE6D24)](https://meetstream.ai)
[![MIT License](https://img.shields.io/badge/license-MIT-yellow)](LICENSE)

Zoom · Google Meet · Microsoft Teams · Google Calendar · Outlook

</div>

---

## Contents

- [Features](#features)
- [How it works](#how-it-works)
- [Quickstart](#quickstart)
- [Setup](#setup)
- [Usage](#usage)
- [Delivery and retries](#delivery-and-retries)
- [Deployment](#deployment)
- [Project structure](#project-structure)
- [Development](#development)

## Features

- **Meetings:** Zoom, Google Meet and Microsoft Teams, from a link sent on WhatsApp
- **Calendars:** Google Calendar and Outlook / Microsoft 365; each user picks which meetings get a bot
- **Notes:** summary, key decisions, discussion points, and action items with owner and due date, written in the meeting's language
- **AI models:** OpenAI, Anthropic, Gemini, xAI Grok or any OpenAI-compatible service, set per user; keys stored encrypted
- **Sharing:** only you, teammates who were in the meeting, or a WhatsApp notes group
- **Commands:** `stop` (bot leaves the call), `login` (settings link)
- **Meeting controls:** recording notice in the meeting chat, skip one calendar meeting
- **Reliable delivery:** signed webhooks, de-duplication, 24-hour retries and a check for bots that go quiet
- **Passwordless sign-up:** each number proves itself by sending a one-time code on WhatsApp

## How it works

```
 you, on WhatsApp: https://meet.google.com/abc-defg-hij
        │
        ▼
 notetaker ──► MeetStream bot joins the call, records and transcribes it
        │
        ▼  meeting ends
 your AI model writes the notes ──► WhatsApp: summary, decisions,
                                    discussion points, action items
```

- [MeetStream](https://meetstream.ai) puts a bot in the call, records and
  transcribes it, and tells the app by webhook when the transcript is ready.
- The [WhatsApp Cloud API](https://developers.facebook.com/docs/whatsapp/cloud-api)
  carries the conversation: links and commands in, notes out.
- The user's AI model turns the transcript into notes, formatted with WhatsApp's
  bold and italics and split into numbered parts when long.

<p align="center"><img src="docs/assets/notes-whatsapp.png" alt="WhatsApp chat with the notetaker: a Google Meet link is sent, the notetaker replies that it is joining, then sends meeting notes with attendees, summary, key decisions, discussion points and action items with owners and due dates" width="640"></p>

## Quickstart

**Requirements:** Python 3.12+, a [MeetStream](https://app.meetstream.ai) API
key, a [WhatsApp Cloud API](https://developers.facebook.com/docs/whatsapp/cloud-api/get-started)
app, an AI provider key, and a public HTTPS address (for local use, a tunnel
such as [ngrok](https://ngrok.com)).

```bash
# 1. Install
git clone https://github.com/meetstream-ai/whatsapp-meeting-notetaker.git && cd whatsapp-meeting-notetaker
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[test]"

# 2. Start a tunnel and copy its https:// address
ngrok http 8000

# 3. Configure (second terminal)
source .venv/bin/activate                              # Windows: .venv\Scripts\activate
cp .env.example .env                                   # Windows: copy .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"                                 # → SESSION_SECRET
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"    # → ENCRYPTION_KEY
#    set PUBLIC_BASE_URL to the tunnel address, then add the MeetStream, Meta and AI keys

# 4. Run
uvicorn app.main:app --port 8000

# 5. Point the webhooks at the tunnel (see Setup)
#    MeetStream: <tunnel>/webhooks/meetstream     Meta: <tunnel>/webhooks/whatsapp

# 6. Check every connection (third terminal)
source .venv/bin/activate                              # Windows: .venv\Scripts\activate
python -m app.check                                    # fix anything marked FAIL
```

Then send any Zoom, Google Meet or Teams link to the notetaker's WhatsApp
number. The app refuses to start with a `SESSION_SECRET` under 32 characters or
an `http://` address. Settings are read at start-up, so restart the app after
editing `.env` (for example after adding the MeetStream signing secret or a new
WhatsApp token).

> **Tip:** a free ngrok account includes one fixed domain (Dashboard → Domains).
> Start the tunnel with `ngrok http --url=https://<your-domain> 8000` so the
> address and webhooks stay the same across restarts.

## Setup

### Configuration

All settings live in `.env`; [`.env.example`](.env.example) documents every
variable. The main groups:

| Group | Variables |
|---|---|
| MeetStream | `MEETSTREAM_API_KEY`, `MEETSTREAM_WEBHOOK_SECRET` |
| WhatsApp | `META_ACCESS_TOKEN`, `META_PHONE_NUMBER_ID`, `META_APP_SECRET`, `META_VERIFY_TOKEN`, `META_WABA_ID`, `NOTETAKER_NUMBER` |
| Web app | `PUBLIC_BASE_URL`, `SESSION_SECRET`, `ENCRYPTION_KEY`, `OWNER_WHATSAPP_NUMBER` (optional) |
| Default AI (optional) | `AI_PROVIDER`, `AI_API_KEY`, `AI_MODEL`, `AI_BASE_URL` |
| Calendars (optional) | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `MICROSOFT_CLIENT_ID`, `MICROSOFT_CLIENT_SECRET` |

### MeetStream

1. Create an API key at [app.meetstream.ai](https://app.meetstream.ai).
2. **Configure > Webhooks**: add `https://<your public address>/webhooks/meetstream`.
   Keep the default events and also tick `bot.denied`, `bot.notallowed` and
   `bot.kicked`. Copy the signing secret; it is shown once.
3. For Zoom, save your Zoom app's credentials under **Integrations > Zoom**.
4. Keep **Calendar > Auto-schedule bots** off; the app books calendar bots
   itself, following each user's rule.

### WhatsApp (Meta)

| Step | Where | Gives you (`.env`) |
|---|---|---|
| Create an app with the WhatsApp product | developers.facebook.com → My Apps | — |
| Note the sending number's IDs | WhatsApp → API Setup | `META_PHONE_NUMBER_ID`, `META_WABA_ID`, `NOTETAKER_NUMBER` |
| Copy the app secret | App settings → Basic | `META_APP_SECRET` |
| Make a system user and a never-expiring token | Business Settings → System users | `META_ACCESS_TOKEN` |
| Pick any random string | — | `META_VERIFY_TOKEN` |
| Set the webhook and subscribe to `messages` | WhatsApp → Configuration | — |
| Link the WhatsApp account to the app | one API call (step 4) | — |
| Add a privacy policy URL and publish the app | App settings → Basic | — |
| Submit the two templates | `python -m app.check --create-templates` | — |

1. Create an app with the WhatsApp product and a WhatsApp Business account, and
   add the number the notetaker sends from (not the number paired with
   MeetStream for calls).
2. **Token:** Business Settings > System users > Add (Admin), assign the app
   (Manage app) and the WhatsApp account (Everything), then generate a token with
   `whatsapp_business_messaging` and `whatsapp_business_management`, expiry
   Never. The dashboard's temporary token stops working (error 131005) once the
   app is published.
3. **Webhook:** WhatsApp > Configuration, callback
   `https://<your public address>/webhooks/whatsapp`, verify token
   `META_VERIFY_TOKEN`. Subscribe to `messages`, and to
   `group_lifecycle_update` for notes groups.
4. **Link the WhatsApp Business Account to the app**, so incoming messages reach
   it: `POST https://graph.facebook.com/v25.0/<META_WABA_ID>/subscribed_apps`
   with your token. A `GET` on the same address should list your app.
5. **Publish the app.** It needs a privacy policy URL; the app serves one at
   `/privacy`.
6. **Templates:** submit two **Utility** templates in English (`en`):
   * `notes_ready`: `Your notes for {{1}} on {{2}} are ready.` with a
     quick-reply button `Send notes`
   * `notes_error`: `Notes for {{1}} could not be produced because {{2}}. Reply here if you need help.`

   Meta approves templates once the WhatsApp Business account can send: a
   payment method, a complete business profile (Legal Name, Country, Website)
   and business verification. Check with `GET /<WABA_ID>?fields=health_status`.
   Before approval, notes are delivered within WhatsApp's 24-hour window, which
   covers testing.

### Calendars (optional)

* **Google:** create an OAuth client (Web application) with the redirect
  `<PUBLIC_BASE_URL>/calendar/callback/google` and the scopes
  `calendar.events.readonly`, `calendar.readonly`, `userinfo.email` and
  `userinfo.profile`. While the consent screen is in Testing, add users as test
  users and they reconnect every 7 days; publishing it (with Google's
  verification) makes access permanent.
* **Outlook:** register a multitenant app in Microsoft Entra with the redirect
  `<PUBLIC_BASE_URL>/calendar/callback/outlook`, a client secret, and the
  delegated permissions `offline_access`, `openid`, `profile`, `email`,
  `User.Read` and `Calendars.Read`.
* A provider without IDs in `.env` is not offered.

### Check the setup

```bash
python -m app.check                     # OK / WARN / FAIL for each connection
python -m app.check --create-templates  # submit missing templates to Meta
```

It checks settings, the MeetStream key, that Meta's sending number matches
`NOTETAKER_NUMBER`, template approval (with `META_WABA_ID`), and that
`PUBLIC_BASE_URL` reaches the running app. MeetStream dashboard settings are
listed for checking by hand.

## Usage

### Sign up

1. Open `PUBLIC_BASE_URL`. The page shows a code such as `JOIN K7M2QX` and a
   button that opens WhatsApp with it filled in.
2. Send it from the number that should get notes. Codes work once, for 10
   minutes.
3. The notetaker replies with a one-use sign-in link (15 minutes). Send
   **login** any time for a new one.

Set `OWNER_WHATSAPP_NUMBER` to register your own number at start-up instead.

### Settings

* **AI service:** provider, model name and API key (shown only as its last four characters).
* **Who receives your notes:** only you, you and teammates who were in the
  meeting, or your WhatsApp notes group.
* **WhatsApp notes group:** the notetaker creates a group with an invite link
  (up to 8 people) and posts every meeting's notes there.
* **Team:** create one and share its invite code, or join one.
* **Calendars:** connect Google or Outlook and choose which meetings get a bot:
  every meeting with a link except ones you declined, only meetings you
  organise, or none. Upcoming meetings can be skipped one by one.

### Commands

| Send | Effect |
|---|---|
| a Zoom, Meet or Teams link | the bot joins the call |
| `stop` | the bot leaves the current meeting (notes of what was recorded follow); a calendar bot that has not joined is cancelled |
| `login` | a new sign-in link |

### Calendar meetings

Every 5 minutes the app reads each connected calendar's meetings for the next
24 hours from MeetStream and books a bot for each one that fits the owner's
rule. A moved meeting moves its bot and a deleted one cancels it. If a
meeting's link changes, send the new link on WhatsApp.

* For a meeting created within ~5 minutes of its start, send the link on WhatsApp.
* A meeting on several users' calendars gets one bot; the others receive the
  notes through team sharing.
* A change to the joining rule applies to meetings booked after it.

### Teams and groups

Teammates are matched from the meeting's attendees to the calendar invite, so
each teammate connects a calendar. Links sent on WhatsApp carry no attendee
list, so their notes go to the sender. Errors go to the meeting's owner.

Notes groups use WhatsApp's Groups API, available to Official Business
Accounts; the notetaker posts in groups it created. If a group post fails, the
notes go to the owner with a line saying so.

### Recording consent

On every platform the bot posts a message in the meeting chat saying it is
taking notes and how to remove it (`BOT_MESSAGE`). Recording laws differ by
place; whoever sends the bot is responsible for getting consent where required.

## Delivery and retries

* **Inside WhatsApp's 24-hour window** (you messaged the notetaker in the last
  24 hours; sending the link counts), the full notes arrive as chat messages.
* **Outside it**, you get an approved "notes ready" template with a **Send
  notes** button; tap it and the notes follow.
* **Temporary failures** are retried for up to 24 hours (after 1, 5, 15 and 30
  minutes, then hourly), including WhatsApp token errors (131005, 190), so notes
  wait for a fixed token (restart the app after replacing it). Permanent failures, such as an empty transcript, are
  reported straight away.
* **Quiet bots** are checked: after 15 minutes without a webhook, the app asks
  MeetStream for the bot's status and sends the notes or the reason it ended.
* **At-least-once delivery:** each part is recorded once WhatsApp accepts it.
  If the app restarts between the two, that part is sent again rather than lost.
* **Webhooks** are verified (Meta's `X-Hub-Signature-256`, MeetStream's signing
  secret) and de-duplicated, and each bot is created with an idempotency key.
* **Retention:** notes are deleted an hour after every recipient has them, or
  after 7 days if some never request them. MeetStream deletes recordings and transcripts after 48 hours.

## Deployment

```bash
docker compose up -d          # reads .env; SQLite is kept on the notetaker-data volume
```

The image runs as a non-root user, checks `/health`, and listens on `PORT`
(default 8000).

Production checklist:

1. Complete Meta business verification and use a real number with a
   system-user token. Notes groups need an Official Business Account.
2. Publish the Google consent screen so calendar access does not expire.
3. Host behind HTTPS and use that address in `PUBLIC_BASE_URL`, both webhooks
   and the calendar redirects.
4. Use fresh secrets and keys in the server's `.env`.
5. Subscribe Meta's webhook to `group_lifecycle_update` to use notes groups.
6. Run `python -m app.check`, then a test meeting.

## Project structure

```
app/
  main.py               FastAPI app: routes, retry loop and calendar scheduler
  pipeline.py           link → bot → transcript → notes, plus the quiet-bot check
  meetstream.py         MeetStream API: bots, transcripts, calendars
  whatsapp.py           WhatsApp Cloud API: text, templates, error codes
  delivery.py           notes in parts, or a "notes ready" template
  notes.py              notes prompt for each AI provider, WhatsApp formatting
  scheduler.py          books bots for upcoming calendar meetings
  retry.py              retries temporary failures for up to 24 hours
  db.py                 SQLite: users, teams, meetings, deliveries
  accounts.py, crypto.py  sign-up codes, sign-in links, encrypted AI keys
  links.py              finds Zoom, Google Meet and Teams links
  check.py              python -m app.check
  routes/               webhooks, settings pages, calendar sign-in
  templates/            sign-up, settings and privacy pages
tests/                  end-to-end tests with MeetStream, WhatsApp and the AI mocked
docs/                   design document, case study and research notes
```

## Development

```bash
pip install -e ".[test]"
pytest
```

The tests run the whole loop with no keys needed. CI runs them on Python 3.12
to 3.15 and builds the Docker image for every push and pull request.

- Changes: [CHANGELOG.md](CHANGELOG.md)
- Contributing: [CONTRIBUTING.md](CONTRIBUTING.md)
- Security: [SECURITY.md](SECURITY.md)
- Design: [docs/designs/whatsapp_notetaker.md](docs/designs/whatsapp_notetaker.md)
- Comparison with other notetakers: [docs/case_study.md](docs/case_study.md)
- MeetStream: [docs](https://docs.meetstream.ai) · [dashboard](https://app.meetstream.ai)

## License

[MIT](LICENSE)
