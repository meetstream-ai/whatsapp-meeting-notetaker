"""Find a meeting link MeetStream can join in a message, and name its platform."""

import re
from urllib.parse import urlparse

URL = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)

PLATFORM_NAMES = {
    "zoom": "Zoom meeting",
    "google_meet": "Google Meet meeting",
    "teams": "Teams meeting",
}


def platform_of(url: str) -> str | None:
    """The platform of a joinable meeting link, or None (home pages are not joinable)."""
    try:
        parts = urlparse(url)
        host = (parts.hostname or "").lower()
    except ValueError:  # for example an unbalanced "[" in the host
        return None
    path = parts.path
    if host == "meet.google.com" and re.fullmatch(r"/[a-z]{3}-[a-z]{4}-[a-z]{3}/?", path):
        return "google_meet"
    zoom_host = host in ("zoom.us", "zoomgov.com") or host.endswith((".zoom.us", ".zoomgov.com"))
    if zoom_host and re.search(r"/(j|w|s|wc(/join)?)/\d{9,11}\b", path):
        return "zoom"
    if host in ("teams.microsoft.com", "teams.live.com") and re.match(r"/(l/meetup-join|meet)/", path):
        return "teams"
    return None


def find_meeting_link(text: str) -> tuple[str, str] | None:
    """(link, platform) for the first joinable link in the text."""
    for match in URL.finditer(text or ""):
        link = match.group(0).rstrip(".,;:!?)]}")
        platform = platform_of(link)
        if platform:
            return link, platform
    return None
