# Case study: how other notetakers work, and what this one adopts

Date: 2026-12-02. Sources are vendor help pages and third-party articles found by
web search; most were read as search summaries, not opened in full. Each claim
names its source.

## What the leading notetakers do

| Area | What others do | Source |
|---|---|---|
| Joining | Join calendar meetings automatically, with a choice of which (all, only hosted, only with teammates, only when invited). | Fireflies auto-join settings |
| Joining one-off meetings | Paste a meeting link to send the notetaker to a meeting not on the calendar. | Practifi "Send Notetaker"; ClickUp feedback |
| Skipping one meeting | A list of upcoming meetings with an on/off toggle for each; Read AI asks for it at least 15 minutes before the start. | [Fireflies upcoming meetings](https://guide.fireflies.ai/articles/2596333792-upcoming-meetings-module-faqs); [Granola on Read AI](https://www.granola.ai/blog/how-to-turn-off-ai-meeting-notes-in-microsoft-teams-notion-and-readai) |
| Telling people they are recorded | The bot joins as a visible participant whose name says it records, and posts a message in the meeting chat. Fathom also emails outside attendees beforehand. | [Fireflies consent guide](https://guide.fireflies.ai/articles/7003995379); [Fireflies compliance blog](https://fireflies.ai/blog/meeting-compliance-with-fireflies/); [Fathom consent](https://help.fathom.video/en/articles/294272) |
| Removing the bot | Anyone can remove it from the participant list; Fireflies also leaves when someone types `/ff leave` in the chat. | [Fireflies removal](https://guide.fireflies.ai/articles/7098191513-how-to-remove-fireflies-from-a-meeting); university guidance (Cornell, Waterloo) |
| Notes content | Summary, decisions, topics, and action items with an owner and a due date when one is said. | [Fireflies action items](https://fireflies.ai/blog/ai-action-items); Read AI articles |
| Meeting details | Title, date and attendees at the top of the notes. | Read AI articles |
| Languages | Notes in many languages (Circleback claims over 100). How Fireflies and Read AI choose the notes' language was not found. | [Circleback comparison](https://circleback.ai/compare/fathom-vs-readai) |
| Delivery | Email recap to the user, the team or every invitee; Fireflies also sends WhatsApp with a link to the full recap. | Fireflies recap and WhatsApp guides |
| Keeping data | Most keep everything until deleted; Fireflies lets users set deletion periods. | Fireflies retention guide |
| Extras | A searchable library, chat about past meetings, analytics, CRM sync. | Vendor pages |

## What this notetaker already matched

Calendar auto-join with per-user rules, sending a link for other meetings, team
sharing limited to the team, short data retention, and the four-part notes.

## Adopted in this change

1. **Recording notice in the meeting chat.** On Zoom, Google Meet and Teams the
   bot posts a short message saying it is taking notes and how to remove it,
   like Fireflies. The text is a setting.
2. **"stop" on WhatsApp removes the bot.** The equivalent of `/ff leave`, sent
   from WhatsApp instead of the meeting chat. Notes are still written from what
   was recorded before it left.
3. **Upcoming meetings with a Skip button** on the settings page, like the
   Fireflies and Read AI toggles. A skipped meeting is not booked again.
4. **Action items with owner and due date**, only when they were said.
5. **Attendees at the top of the notes**, taken from the speakers in the
   transcript.
6. **Notes in the meeting's language**, the language most of the meeting was
   spoken in.

## Not adopted, and why

* **Emailing attendees before the meeting (Fathom):** email delivery is a
  non-goal, and the app does not know outside attendees' consent rules.
* **Chat or questions about past meetings, a meeting library, analytics:**
  non-goals; notes live in WhatsApp and are deleted after delivery.
* **A link to a full recap page (Fireflies' WhatsApp format):** rejected earlier
  in the design; full notes are sent as messages instead.
* **Recording rules by keyword or domain (Fireflies):** useful, but more
  settings than a simple notetaker needs; the joining rule and Skip cover most
  cases.

## Caution

A chat notice is not consent. Recording laws differ by country and state; the
person who sends the bot is responsible for getting consent where it is needed.
