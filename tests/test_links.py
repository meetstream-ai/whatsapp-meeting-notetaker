from app.links import find_meeting_link, platform_of


def test_platforms():
    assert platform_of("https://meet.google.com/abc-defg-hij") == "google_meet"
    assert platform_of("https://us02web.zoom.us/j/81234567890?pwd=xyz") == "zoom"
    assert platform_of("https://zoom.us/wc/join/81234567890") == "zoom"
    assert platform_of("https://teams.microsoft.com/l/meetup-join/19%3ameeting_x/0") == "teams"
    assert platform_of("https://teams.live.com/meet/9876543210") == "teams"


def test_home_pages_and_other_sites_rejected():
    for url in (
        "https://web.whatsapp.com/",
        "https://call.whatsapp.com/voice/AbC123",  # WhatsApp calls are a separate project
        "https://meet.google.com/",
        "https://zoom.us/my/someone",
        "https://teams.microsoft.com/",
        "https://example.com/j/81234567890",
        "https://meet.google.com.evil.com/abc-defg-hij",
    ):
        assert platform_of(url) is None, url


def test_link_inside_text():
    assert find_meeting_link("join here: https://meet.google.com/abc-defg-hij.") == (
        "https://meet.google.com/abc-defg-hij",
        "google_meet",
    )
    assert find_meeting_link("no link here") is None
    assert find_meeting_link("see https://call.whatsapp.com/voice/x1 then https://meet.google.com/abc-defg-hij")[1] == "google_meet"


def test_unparsable_link_is_not_a_meeting():
    assert platform_of("https://[abc/j/123456789") is None
    assert find_meeting_link("join https://[abc now") is None
