import json

import pytest

from app.errors import TemporaryError
from app.notes import format_notes, parse_notes, split_messages

NOTES = {"summary": "S", "key_decisions": ["D1"], "discussion_points": [], "action_items": ["A1", "A2"]}


def test_parse_valid_reply_with_extra_text():
    notes = parse_notes("Here you go:\n```json\n" + json.dumps(NOTES) + "\n```")
    assert notes["key_decisions"] == ["D1"]
    assert notes["action_items"] == [{"task": "A1", "owner": "", "due": ""}, {"task": "A2", "owner": "", "due": ""}]


@pytest.mark.parametrize(
    "reply", ["not json", "{}", '{"summary": "S", "key_decisions": "one"}', '{"summary": 3}']
)
def test_malformed_reply_is_temporary(reply):
    with pytest.raises(TemporaryError):
        parse_notes(reply)


def test_missing_parts_become_empty():
    assert parse_notes('{"summary": "S"}')["action_items"] == []


def test_format_marks_empty_parts():
    text = "\n\n".join(format_notes(NOTES, "Zoom meeting", "2 Dec 2026, 10:00 (UTC)"))
    assert "*Discussion points*\nNone recorded." in text
    assert "• A1\n• A2" in text
    assert text.startswith("*Meeting notes: Zoom meeting*")


def test_short_notes_are_one_message():
    sections = format_notes(NOTES, "T", "W")
    assert split_messages(sections, 4000) == ["\n\n".join(sections)]


def test_long_notes_split_and_numbered():
    many = {**NOTES, "action_items": [f"Task number {i} with some words" for i in range(60)]}
    messages = split_messages(format_notes(many, "T", "W"), 300)
    assert len(messages) > 1
    assert all(len(m) <= 300 for m in messages)
    assert messages[0].startswith(f"(1/{len(messages)}) ")
    joined = "".join(messages)
    assert all(f"Task number {i} " in joined for i in range(60))  # nothing lost


def test_very_long_line_is_cut():
    messages = split_messages(["x" * 1000], 300)
    assert all(len(m) <= 300 for m in messages)
    assert sum(m.count("x") for m in messages) == 1000


def test_non_text_reply_is_temporary():
    from app.errors import TemporaryError

    with pytest.raises(TemporaryError):
        parse_notes({"summary": "x"})
