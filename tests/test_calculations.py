"""Every figure WINK reports, checked against data with known answers."""
import csv
import io
from datetime import datetime, timedelta
from types import SimpleNamespace

from wink import config
from wink.extensions import db_cursor
from wink.services.analytics import (compute_engagement_insights, get_admin_token_usage,
                                     get_all_token_usage, get_questions_this_month, get_student_summaries,
                                     get_total_token_usage, get_wrapped_stats, log_token_usage)
from wink.services.insights import get_deadline_followthrough, get_export_rows, get_insights_extra
from wink.services.progress import get_progress_summary, get_student_progress
from wink.timeutil import utcnow_naive

NOW = utcnow_naive().replace(microsecond=0)


def student(cur, email, joined_days=30, **extra):
    cur.execute("""INSERT INTO students(email,password_hash,first_name,last_name,classification,major,timezone,created_at)
                   VALUES(%s,'x','A','B','Freshman','CS','America/Denver',%s) RETURNING id""",
                (email, NOW - timedelta(days=joined_days)))
    sid = cur.fetchone()["id"]
    for column, value in extra.items():
        cur.execute(f"UPDATE students SET {column}=%s WHERE id=%s", (value, sid))
    return sid


def event(cur, sid, kind, at, payload="{}"):
    cur.execute("INSERT INTO events(student_id,event_type,payload,created_at) VALUES(%s,%s,%s,%s)",
                (sid, kind, payload, at))


def visit(cur, sid, at, seconds, page="chat"):
    cur.execute("INSERT INTO active_time VALUES(%s,%s,%s,%s,%s,%s)",
                (sid, f"v{at.timestamp()}{page}", page, at, at + timedelta(seconds=seconds), seconds))


def usage(searches=0, **tokens):
    values = {"input_tokens": 0, "output_tokens": 0, "cache_creation_input_tokens": 0,
              "cache_read_input_tokens": 0, **tokens}
    return SimpleNamespace(server_tool_use=SimpleNamespace(web_search_requests=searches), **values)


def test_ai_cost_counts_tokens_cache_and_web_searches(app):
    with app.app_context():
        with db_cursor(commit=True) as cur:
            cur.execute("TRUNCATE token_usage")
            one, admin = student(cur, "a@example.edu"), student(cur, "admin@example.edu", is_admin=True)
        log_token_usage(one, "chat", "claude-sonnet-5",
                        usage(3, input_tokens=1_000_000, output_tokens=100_000,
                              cache_creation_input_tokens=200_000, cache_read_input_tokens=1_000_000))
        log_token_usage(admin, "chat", "claude-haiku-4-5-20251001", usage(input_tokens=1_000_000))
        log_token_usage(None, "school_lookup", "claude-haiku-4-5-20251001", usage(2, output_tokens=200_000))
        with db_cursor() as cur:
            # 2.00 + 1.00 + 0.50 + 0.20 tokens, plus 3 searches at a cent each
            assert get_total_token_usage(cur) == {"total_tokens": 2_300_000, "total_estimated_cost_usd": 3.73}
            assert get_admin_token_usage(cur)["admin_estimated_cost_usd"] == 1.0
            assert get_all_token_usage(cur)["all_estimated_cost_usd"] == 3.73 + 1.0 + 1.02
            assert get_student_summaries(cur)[0]["estimated_cost_usd"] == 3.73
            cost = get_insights_extra(cur)["cost_outlook"]
            assert cost["total_cost"] == 3.73 and cost["per_student_per_week"] == 3.73
            assert cost["projections"][0] == {"students": 100, "per_week": 373.0, "per_semester": 5968.0}


def test_an_evening_check_off_on_the_due_date_is_on_time(app):
    due = (NOW - timedelta(days=10)).date()
    evening = datetime(due.year, due.month, due.day) + timedelta(days=1, hours=2)  # 7 or 8 PM in Denver
    next_day = evening + timedelta(hours=12)
    with app.app_context(), db_cursor(commit=True) as cur:
        sid = student(cur, "a@example.edu")
        for done, at in ((True, evening), (True, next_day), (False, None)):
            cur.execute("""INSERT INTO deadlines(student_id,course,title,due_date,status,completed,completed_at)
                           VALUES(%s,'MATH','t',%s,'confirmed',%s,%s)""", (sid, due, done, at))
        assert get_deadline_followthrough(cur)[sid] == {
            "student_id": sid, "past_due": 3, "completed": 2, "on_time": 1, "overdue_open": 1}
    with app.app_context():
        summary = get_progress_summary(sid)
        assert summary["completion"] == {"total": 3, "completed": 2, "on_time": 1}
        assert summary["by_course"][0]["on_time"] == 1


def test_sessions_and_averages_match_the_time_column(app):
    start = NOW - timedelta(days=3)
    with app.app_context(), db_cursor(commit=True) as cur:
        one, two = student(cur, "a@example.edu"), student(cur, "b@example.edu")
        visit(cur, one, start, 600)
        visit(cur, one, start + timedelta(minutes=15), 300, "calendar")  # same visit
        visit(cur, one, start + timedelta(hours=5), 120)                 # came back later
        visit(cur, two, start, 180)
        for sid in (one, two):
            event(cur, sid, "login", start - timedelta(days=9))          # old sign-in, no pages
        rows = {r["id"]: r for r in get_student_summaries(cur)}
        assert (rows[one]["sessions"], rows[one]["page_time_minutes"]) == (2, 17.0)
        out = compute_engagement_insights(cur)
        assert out["total_sessions"] == 3 and out["avg_session_minutes"] == 6.7  # 20 minutes over 3
        assert out["by_university"][0]["sessions"] == 3
        exported = {r["student_id"]: r for r in get_export_rows(cur, anonymize=False)}
        assert (exported[one]["sessions"], exported[one]["time_spent_minutes"]) == (2, 17.0)


def test_retention_and_typical_first_question(app):
    with app.app_context(), db_cursor(commit=True) as cur:
        back = student(cur, "a@example.edu")
        once = student(cur, "b@example.edu")
        new = student(cur, "c@example.edu", joined_days=1)   # too new to have "returned"
        for sid, days in ((back, 6), (new, 0)):
            event(cur, sid, "page_view", NOW - timedelta(days=days))
        joined = NOW - timedelta(days=30)
        event(cur, back, "question_asked", joined + timedelta(minutes=10), '{"q":"x"}')
        event(cur, once, "question_asked", joined + timedelta(minutes=20), '{"q":"x"}')
        event(cur, new, "question_asked", NOW - timedelta(days=1) + timedelta(minutes=900), '{"q":"x"}')
        for sid, seconds in ((back, 120), (once, 240)):
            # Seen days before the question, then away: only time in WINK counts.
            visit(cur, sid, joined - timedelta(days=2), seconds)
            visit(cur, sid, joined + timedelta(days=1), 600)  # after the question
        out = compute_engagement_insights(cur)
        assert out["retention_pct"] == 50.0
        assert out["avg_minutes_to_first_question"] == 3.0


def test_personal_counts_use_the_students_clock(app):
    with app.app_context():
        with db_cursor(commit=True) as cur:
            sid = student(cur, "a@example.edu", joined_days=100)
            # 03:00 UTC is still the previous evening in Denver.
            base = (NOW - timedelta(days=5)).replace(hour=3, minute=0, second=0)
            for at in (base, base + timedelta(hours=20)):   # two Denver days in a row
                event(cur, sid, "question_asked", at, '{"q":"x"}')
        wrapped = get_wrapped_stats(sid)
        assert wrapped["total_questions"] == 2 and wrapped["longest_streak_days"] == 2
        summary = get_progress_summary(sid)
        assert summary["active_days"] == 2 and summary["questions_asked"] == 2
        assert summary["daily_activity"][0]["date"] == (base - timedelta(days=1)).date().isoformat()
        assert get_questions_this_month(sid) in (0, 1, 2)
        assert get_student_progress(sid)["snapshot"]["deadlines_completed"] == 0


def test_analytics_page_data_and_export_download(app, client):
    with app.app_context(), db_cursor(commit=True) as cur:
        admin = student(cur, "admin@example.edu", is_admin=True, email_verified=True,
                        terms_accepted_at=NOW, terms_version=config.TERMS_VERSION)
        sid = student(cur, "a@example.edu")
        visit(cur, sid, NOW - timedelta(days=1), 90)
    with client.session_transaction() as s:
        s["sid"] = admin
        s["mfa_verified"] = True
    data = client.get("/analytics-data-full?tz=America/Denver").get_json()
    assert data["total_students"] == 1 and data["total_sessions"] == 1
    assert data["students"][0]["page_time_minutes"] == 1.5
    text = client.get("/analytics-export.csv?anonymize=1").get_data(as_text=True).lstrip("\ufeff")
    row = next(csv.DictReader(io.StringIO(text)))
    assert row["time_spent_minutes"] == "1.5" and row["sessions"] == "1"
