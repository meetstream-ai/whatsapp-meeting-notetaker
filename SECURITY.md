# Security

## Reporting a vulnerability

Please report security issues privately, not in a public issue: email
**hello@meetstream.ai** with "Security" in the subject, or use GitHub's
**Report a vulnerability** button on this repository's **Security** tab.

Include what you found, how to reproduce it, and what it affects. We'll acknowledge the
report, keep you updated while we fix it, and credit you if you'd like.

## Running it safely

- Keep keys in the environment or your host's secret store, never in the repository or
  image. `.env` is git-ignored and left out of the Docker image.
- Only numbers that sign up are answered: each proves itself by sending a one-time
  code from WhatsApp. Every bot records other people and spends MeetStream minutes,
  so the notetaker never answers strangers.
- WhatsApp webhooks are verified with your Meta app secret (`X-Hub-Signature-256`) and
  MeetStream webhooks with their signing secret. Don't put either in logs or screenshots.
- Users' AI keys are stored encrypted with `ENCRYPTION_KEY`. Losing that key makes the
  saved AI keys unreadable; leaking it exposes them.
- Recording laws differ by place. Whoever sends the bot must get consent where it is
  required; the bot's chat notice is not consent.
