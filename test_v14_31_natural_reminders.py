from datetime import datetime

from orchestration.natural_reminders import parse_reminder_action, parse_scheduled_reminder, parse_tomorrow_reminder


def test_tomorrow_reminder_is_deterministic_in_saved_timezone():
    item, code = parse_tomorrow_reminder(
        "Remind me tomorrow at 9:30 AM to review my code", "Asia/Kolkata",
        now=datetime.fromisoformat("2026-10-13T19:00:00+05:30"),
    )
    assert code == "OK"
    assert item is not None
    assert item.title == "review my code"
    assert item.due_at_iso == "2026-10-14T09:30:00+05:30"


def test_missing_timezone_and_ambiguous_phrase_do_not_parse():
    assert parse_tomorrow_reminder("Remind me tomorrow at 9 AM to call", "")[1] == "TIMEZONE_REQUIRED"
    assert parse_tomorrow_reminder("Remind me tomorrow to call", "UTC")[1] == "UNSUPPORTED_OR_AMBIGUOUS"


def test_reminder_actions_require_an_explicit_id():
    assert parse_reminder_action("Complete my reminder rem_a1b2") == ("COMPLETE", "rem_a1b2")
    assert parse_reminder_action("Cancel reminder about report") == ("", "")


def test_explicit_iso_date_uses_saved_timezone_and_rejects_past_time():
    item, code = parse_scheduled_reminder(
        "Remind me on 2026-10-15 at 9 AM to review my code", "Asia/Kolkata",
        now=datetime.fromisoformat("2026-10-13T19:00:00+05:30"),
    )
    assert code == "OK"
    assert item is not None
    assert item.due_at_iso == "2026-10-15T09:00:00+05:30"
    assert parse_scheduled_reminder(
        "Remind me on 2026-10-13 at 9 AM to review my code", "Asia/Kolkata",
        now=datetime.fromisoformat("2026-10-13T19:00:00+05:30"),
    )[1] == "PAST_DUE"
