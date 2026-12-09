# Changelog

## Unreleased

- "stop" is saved before MeetStream is asked, so a crash or a MeetStream
  outage cannot lose it: the retry loop finishes it. The reply says when it is
  still being retried.
- A calendar booking whose reply was lost is recovered only from a bot that
  carries this meeting's id, so another app using the same MeetStream key
  cannot be mistaken for it.
- OpenAI-compatible note calls connect to the address that was checked, on a
  fresh connection, so a DNS change between check and call cannot redirect
  them to a private address. The certificate is still checked for the real
  name.
- Fixes from a full CodeRabbit review:
  - A bot left on "Failed" or "ERROR" without its last event is now reported;
    "Stopped" must be seen on two checks before a meeting is closed, since a
    bot that recorded passes through it.
  - An unreadable transcript reply is retried instead of reported as no speech;
    a transcript grouped by speaker is put back in speaking order.
  - Calendar start times are stored in UTC.
  - AI addresses: a malformed one is refused with a message, the name lookup no
    longer blocks the app, and http:// is only allowed to private addresses.
  - Notes: parts already posted to a group are not skipped when the rest go to
    the owner; a part WhatsApp reports undelivered sends the notes again (up to
    twice), and notes are kept an hour after delivery for that.
  - A meeting link sent on WhatsApp is saved before the reply, so a crash cannot
    lose it.
  - Lost-booking recovery survives an event move and a failed status check.
  - Outlook: a mailbox name held by another user is refused before MeetStream
    replaces anything; a disconnect made while connecting is kept.
  - Group creation: a reply from WhatsApp that beats the create call still links.
  - A teammate's shared notes go to the teammate only, never into their own
    notes group.
  - The setup check reads every page of templates.
  - Buttons and links meet 4.5:1 contrast; the Docker run command sets the
    database path.

## 0.2.0 (2026-12-04)

- Web pages restyled like the MeetStream dashboard.

- WhatsApp notes group: the notetaker creates a group, shows its invite link,
  and posts every meeting's notes there when chosen under "Who receives your
  notes"; notes fall back to the owner if the group send fails. Needs an
  Official Business Account.
- A calendar sign-in without calendar access is refused with a clear message.
- Fixed: every meeting sent as a link was cancelled when the call ended
  (MeetStream marks every bot Stopped as it leaves). Only a bot still Stopped
  after 15 quiet minutes is now closed as removed before joining.
- Docs: notes are shared with teammates only for meetings on the owner's
  connected calendar, not for links sent on WhatsApp.
- WhatsApp calls removed: recording calls made on WhatsApp moves to a separate
  project. Call links now get no bot.
- Quickstart starts the tunnel first and shows how to make the two secrets.
- README: a Meta setup checklist mapping each step to its `.env` value.
- `python -m app.check` says "not set" for an empty MeetStream key.
- Security: an empty `META_APP_SECRET` or `MEETSTREAM_WEBHOOK_SECRET` now
  rejects every webhook instead of accepting forged ones.
- Startup refuses a `SESSION_SECRET` under 32 characters and a non-https
  `PUBLIC_BASE_URL` (http is still allowed for localhost).
- A malformed AI reply, or any unexpected error, is retried and reported
  after 24 hours instead of leaving the meeting stuck and blocking the retry loop.
- A "transcription failed" event can no longer race notes being written.
- After `ENCRYPTION_KEY` changes, the settings page asks for the AI key again
  instead of quietly using the server's default key.
- "stop" also cancels a bot still waiting to retry joining, and runs before
  WhatsApp's webhook gets its answer, so a crash cannot lose it.
- Calendar: a meeting MeetStream moved keeps its bot and its notes; a booking
  whose reply was lost is taken back on the next pass; a bot booked while the
  calendar was being disconnected is cancelled; two users racing to connect
  one calendar now get a clear "already connected" message.
- Saved OpenAI-compatible addresses are checked again each time they are used.
- Sign-up codes are redeemed in one database transaction, and a clash with an
  old code draws a new one.
- Odd replies from WhatsApp, MeetStream or Meta's template API are handled
  instead of crashing; `python -m app.check` no longer mistakes another page
  on the tunnel for this app.
- `META_GRAPH_URL` must be https. Docker Compose pins the database to `/data`.
- Smaller fixes: CSRF check refuses an empty session token, the settings page
  is not cached, a late WhatsApp message cannot shorten the reply window, a
  sign-in link cannot be used as it expires, notes deliveries are queued
  before the meeting is marked done, and the app closes its database and
  loops cleanly on shutdown.
- README quickstart: start the app before registering webhooks, and activate
  the venv in each terminal.
- Second review round: only 2xx replies count as sent or booked (redirects
  fail); a booking reply without a bot id is retried, not skipped;
  `MEETSTREAM_BASE_URL` must be https; a "stop" that hits an unexpected error
  tells the user to send it again; an unreadable saved AI key fails with
  "enter it again" instead of falling back to the server's AI service; odd
  transcript and AI reply types are handled; a failed cancel after a calendar
  disconnect is retried on every scheduler pass; connecting a calendar claims
  it locally before MeetStream replaces anything; a lost booking reply is only
  recovered when no other user tried to book the same event.

## 0.1.0 (2026-12-03)

First release.

- Send a Zoom, Google Meet or Microsoft Teams link on WhatsApp; a MeetStream bot joins
  and the notes (summary, key decisions, discussion points, action items) come back on
  WhatsApp.
- Sign-up by WhatsApp code, sign-in links, per-user AI service (OpenAI, Anthropic,
  Gemini, xAI Grok or OpenAI-compatible) with encrypted keys, and teams.
- Google Calendar and Outlook: bots booked for upcoming meetings by each user's joining
  rule, with a per-meeting Skip.
- `stop` and `login` commands, a recording notice in the meeting chat, notes in the
  meeting's language.
- Retries for 24 hours, a check on bots that go quiet, and error messages on WhatsApp.
- `python -m app.check` to test every connection.
