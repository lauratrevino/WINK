import io

from conftest import mark_email_verified
from test_review_fixes import row


def _start(client):
    assert client.post("/demo/start").status_code == 302
    with client.session_transaction() as s:
        return s["sid"]


def _upload(client, name, content=b"notes"):
    return client.post("/upload", data={"file": (io.BytesIO(content), name), "course": "CS", "crn": "1",
                                        "doc_type": "syllabus"}, content_type="multipart/form-data")


def test_demo_uploads_limits_and_fresh_start(app, client):
    sid = _start(client)
    for i in range(5):
        assert _upload(client, f"mine{i}.txt").status_code == 200
    assert _upload(client, "six.txt").status_code == 400
    assert _upload(client, "big.txt", b"x" * (10 * 1024 * 1024 + 1)).status_code == 400
    used = row(app, "SELECT demo_ai_used FROM students WHERE id=%s", (sid,))["demo_ai_used"]
    assert used == 5

    client.post("/logout")
    count = "SELECT COUNT(*) AS n FROM documents WHERE student_id=%s"
    assert row(app, count, (sid,))["n"] == 5
    assert row(app, "SELECT demo_ai_used FROM students WHERE id=%s", (sid,))["demo_ai_used"] == used
    assert _start(client) == sid
    assert row(app, count, (sid,))["n"] == 5
    assert row(app, "SELECT COUNT(*) AS n FROM events WHERE student_id=%s AND event_type='file_uploaded'", (sid,))["n"] == 5

    row(app, "UPDATE students SET demo_ai_used=50 WHERE id=%s RETURNING id", (sid,))
    assert _upload(client, "late.txt").status_code == 429


def test_closing_without_logout_still_starts_fresh(app, client):
    sid = _start(client)
    _upload(client, "mine.txt")
    assert _start(client) == sid
    assert row(app, "SELECT COUNT(*) AS n FROM documents WHERE student_id=%s", (sid,))["n"] == 5
    assert row(app, "SELECT COUNT(*) AS n FROM demo_sessions")["n"] == 1


def test_ai_limit_follows_the_browser_to_a_new_demo(app, client):
    sid = _start(client)
    row(app, "UPDATE students SET demo_ai_used=7, demo_expires_at = NOW() - INTERVAL '1 hour' WHERE id=%s RETURNING id", (sid,))
    # it did some AI work, so the account is kept after it expires
    row(app, "INSERT INTO token_usage(student_id,input_tokens,output_tokens,call_type,model) VALUES(%s,1,1,'chat','test') RETURNING id", (sid,))
    client.post("/logout")
    again = _start(client)
    assert again != sid
    assert row(app, "SELECT demo_ai_used FROM students WHERE id=%s", (again,))["demo_ai_used"] == 7


def test_visitor_report_lists_visits_pages_and_actions(app, client):
    from wink.extensions import db_cursor
    from wink.services.demo_report import visitor_report

    sid = _start(client)
    _upload(client, "syllabus.txt")
    with app.app_context(), db_cursor(commit=True) as cur:
        for visit, page, ago, seconds in (("a", "dashboard", 2000, 60), ("b", "calendar", 1999, 120),
                                          ("c", "chat", 1, 300)):
            cur.execute("""INSERT INTO active_time(student_id,visit,page,started_at,last_at,seconds)
                           VALUES(%s,%s,%s,(NOW() AT TIME ZONE 'UTC') - %s * INTERVAL '1 minute',
                                  (NOW() AT TIME ZONE 'UTC') - %s * INTERVAL '1 minute',%s)""",
                        (sid, visit, page, ago, ago - seconds / 60, seconds))
    with app.test_request_context("/?tz=America/Denver"), db_cursor() as cur:
        report = visitor_report(cur, sid)
    assert (report["total_visits"], report["returned"], report["total_minutes"]) == (2, True, 8.0)
    assert [p["page"] for p in report["visits"][0]["path"]][0].lower().startswith("dash")
    assert any("syllabus.txt" in a["text"] for a in report["visits"][1]["actions"])
    assert client.get(f"/demo-visitor/{sid}").status_code == 403


def test_demo_shuts_down_after_30_idle_minutes_and_time_carries_on(app, client):
    sid = _start(client)
    _upload(client, "mine.txt")
    with client.session_transaction() as s:
        s["demo_seen"] -= 29 * 60
    assert client.get("/dashboard").status_code == 200
    row(app, """INSERT INTO active_time(student_id,visit,page,started_at,last_at,seconds)
                VALUES(%s,'a','dashboard',NOW(),NOW(),120) RETURNING student_id""", (sid,))
    with client.session_transaction() as s:
        s["demo_seen"] -= 31 * 60
    assert client.get("/dashboard").status_code == 302
    ended = row(app, "SELECT ended_reason, duration_seconds FROM demo_sessions WHERE student_id=%s", (sid,))
    assert (ended["ended_reason"], ended["duration_seconds"]) == ("idle", 120)
    assert row(app, "SELECT COUNT(*) AS n FROM documents WHERE student_id=%s", (sid,))["n"] == 5

    assert _start(client) == sid  # same record, so later time adds to the earlier time
    row(app, """INSERT INTO active_time(student_id,visit,page,started_at,last_at,seconds)
                VALUES(%s,'b','calendar',NOW(),NOW(),60) RETURNING student_id""", (sid,))
    client.post("/logout")
    assert row(app, "SELECT duration_seconds FROM demo_sessions WHERE student_id=%s", (sid,))["duration_seconds"] == 180
