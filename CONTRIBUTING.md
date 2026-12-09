# Contributing

Thanks for helping. Bug reports, fixes and new integrations are all welcome.

## Set up

```bash
git clone https://github.com/meetstream-ai/whatsapp-meeting-notetaker.git
cd whatsapp-meeting-notetaker
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\Activate.ps1
pip install -e ".[test]"
```

## Before you open a pull request

```bash
pytest
docker build -t whatsapp-notetaker .
```

CI runs the tests on Python 3.12 and 3.13, and the Docker build.

- **Add a test** for any change in behaviour. Tests mock MeetStream, WhatsApp and the
  AI providers, so they never need keys.
- **Update the docs** if setup or behaviour changes, and add a line to `CHANGELOG.md`.
- **API behaviour:** check the live [MeetStream docs](https://docs.meetstream.ai) and
  [WhatsApp Cloud API docs](https://developers.facebook.com/docs/whatsapp/cloud-api)
  before changing how either API is called. The design doc's
  [live-testing notes](docs/designs/whatsapp_notetaker.md) list behaviour that differs
  from the docs.

## Reporting a bug

Open an issue with what you did, what you expected and what happened, plus the log lines
around it and the output of `python -m app.check`. Leave out keys, phone numbers,
transcripts and other people's details. For security issues, see
[SECURITY.md](SECURITY.md) instead.
