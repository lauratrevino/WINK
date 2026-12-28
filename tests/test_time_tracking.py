"""Time spent counts only real use, and shows in the viewer's time zone."""
from datetime import datetime, timedelta

from wink.extensions import db_cursor
from wink.services.activity import record
from wink.services.analytics import get_demo_usage_stats, page_time_for
from wink.services.demo import end_demo_session
from wink.timeutil import utcnow_naive


def make(cur, demo=False, created="3 hours"):
    cur.execute("""INSERT INTO students(email,password_hash,first_name,last_name,classification,major,is_demo,demo_expires_at,created_at)
                   VALUES(%s,'x','A','B','Freshman','CS',%s,NOW() - INTERVAL '1 hour',NOW() - %s::interval) RETURNING id""",
                (f"t{utcnow_naive().timestamp()}@example.edu", demo, created))
    return cur.fetchone()["id"]


def test_a_report_cannot_claim_more_time_than_has_passed(app):
    with app.app_context(), db_cursor(commit=True) as cur:
        sid = make(cur)
        for _ in range(20):  # 20 instant reports claiming 60 seconds each
            record(cur, sid, "v1", "chat", 3600)
        cur.execute("SELECT seconds FROM active_time WHERE student_id=%s", (sid,))
        assert cur.fetchone()["seconds"] <= 63


def test_demo_left_open_counts_only_the_time_used(app):
    with app.app_context(), db_cursor(commit=True) as cur:
        sid = make(cur, demo=True, created="20 hours")
        start = utcnow_naive() - timedelta(hours=20)
        cur.execute("""INSERT INTO active_time VALUES(%s,'a','dashboard',%s,%s,120),(%s,'b','chat',%s,%s,60)""",
                    (sid, start, start + timedelta(minutes=2), sid, start + timedelta(minutes=2),
                     start + timedelta(minutes=3)))
        end_demo_session(cur, sid, "expired")  # looked around, so the visit history is kept
        cur.execute("SELECT duration_seconds FROM demo_sessions WHERE student_id=%s", (sid,))
        assert [r["duration_seconds"] for r in cur.fetchall()] == [180]
        cur.execute("SELECT 1 FROM students WHERE id=%s", (sid,))
        assert cur.fetchone() is not None
        stats = get_demo_usage_stats(cur)
        assert stats["total_sessions"] == 1 and stats["max_duration_seconds"] == 180
        assert stats["active_now"] == 0


def test_older_activity_is_estimated_once_and_times_use_viewer_zone(app):
    with app.test_request_context("/?tz=America/New_York"), db_cursor(commit=True) as cur:
        sid = make(cur, created="10 days")
        old = datetime(2026, 1, 10, 18, 0)
        for minutes, kind in ((0, "page_view"), (4, "question_asked")):
            cur.execute("INSERT INTO events(student_id,event_type,payload,created_at) VALUES(%s,%s,'{\"page\":\"chat\"}',%s)",
                        (sid, kind, old + timedelta(minutes=minutes)))
        new = datetime(2026, 1, 12, 18, 0)
        cur.execute("INSERT INTO events(student_id,event_type,payload,created_at) VALUES(%s,'page_view','{\"page\":\"chat\"}',%s)",
                    (sid, new))
        cur.execute("INSERT INTO active_time VALUES(%s,'a','chat',%s,%s,90)", (sid, new, new + timedelta(seconds=90)))
        summary = page_time_for(cur, [sid])[sid]
        assert summary["grand_total_minutes"] == 5.5 and summary["session_count"] == 2
        assert summary["totals_by_page"][0]["visits"] == 2
        assert summary["sessions"][0]["start"].endswith("01:00 PM")


def test_activity_route_records_only_signed_in_known_pages(app, client):
    assert client.post("/activity", json={"visit": "v", "path": "/chat-page", "seconds": 5}).status_code == 401
    with app.app_context(), db_cursor(commit=True) as cur:
        sid = make(cur)
        cur.execute("UPDATE students SET is_demo=TRUE, demo_expires_at=NOW() + INTERVAL '1 hour' WHERE id=%s", (sid,))
    with client.session_transaction() as s:
        s["sid"] = sid
        s["is_demo"] = True
    for path in ("/chat-page", "/not-a-page"):
        assert client.post("/activity", json={"visit": path[1:], "path": path, "seconds": 5}).status_code == 204
    with app.app_context(), db_cursor() as cur:
        cur.execute("SELECT page FROM active_time")
        assert [r["page"] for r in cur.fetchall()] == ["chat"]
