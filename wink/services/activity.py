"""Time spent in WINK, and showing dates in the viewer's time zone.

The browser (static/js/activity.js) counts a second only while a WINK page
is visible AND the person has used it in the last few minutes, then reports
the total. A tab left open overnight therefore stops counting shortly after
the person walks away.
"""
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo

from flask import g, has_request_context, request

from .. import config
from ..timeutil import utcnow_naive

MAX_REPORT_SECONDS = 60


def viewer_zone():
    """The time zone of whoever is looking: sent by the page as ?tz= or in the
    browser's tz cookie, otherwise the one saved on their account."""
    names = []
    if has_request_context():
        saved = (g.get("student") or {}).get("timezone")
        names = [request.args.get("tz"), request.cookies.get("tz"), saved]
    for candidate in [n for n in names if n] + [config.APP_TIMEZONE, "UTC"]:
        try:
            ZoneInfo(candidate)
            return candidate
        except Exception:
            continue
    return "UTC"


def to_local(value, zone=None):
    """A stored (UTC) timestamp as a time in the viewer's zone."""
    return value.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone or viewer_zone()))


def record(cur, student_id, visit, page, seconds):
    seconds = max(0, min(int(seconds), MAX_REPORT_SECONDS))
    now = utcnow_naive()
    # One row per page opened. The total can never exceed the time that has
    # really passed since the page was opened.
    cur.execute("""
        INSERT INTO active_time(student_id, visit, page, started_at, last_at, seconds)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (student_id, visit) DO UPDATE SET
            seconds = LEAST(active_time.seconds + EXCLUDED.seconds,
                            EXTRACT(EPOCH FROM (EXCLUDED.last_at - active_time.started_at))::int + 2),
            last_at = EXCLUDED.last_at""",
        (student_id, visit, page, now - timedelta(seconds=seconds), now, seconds))
