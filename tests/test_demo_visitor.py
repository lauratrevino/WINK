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


def test_demo_uploads_limits_and_reset(app, client):
    sid = _start(client)
    for i in range(5):
        assert _upload(client, f"mine{i}.txt").status_code == 200
    assert _upload(client, "six.txt").status_code == 400
    assert _upload(client, "big.txt", b"x" * (10 * 1024 * 1024 + 1)).status_code == 400
    used = row(app, "SELECT demo_ai_used FROM students WHERE id=%s", (sid,))["demo_ai_used"]
    assert used == 5

    assert client.post("/demo/reset").status_code == 302
    count = "SELECT COUNT(*) AS n FROM documents WHERE student_id=%s"
    assert row(app, count, (sid,))["n"] == 5
    assert row(app, "SELECT demo_ai_used FROM students WHERE id=%s", (sid,))["demo_ai_used"] == used
    assert row(app, "SELECT COUNT(*) AS n FROM events WHERE student_id=%s AND event_type='file_uploaded'", (sid,))["n"] == 5

    row(app, "UPDATE students SET demo_ai_used=50 WHERE id=%s RETURNING id", (sid,))
    assert _upload(client, "late.txt").status_code == 429


def test_demo_lasts_seven_days_and_a_return_is_recognised(app, client):
    sid = _start(client)
    hours = row(app, "SELECT EXTRACT(EPOCH FROM demo_expires_at - created_at)/3600 AS h FROM students WHERE id=%s", (sid,))
    assert round(float(hours["h"])) == 168
    client.post("/logout")
    assert _start(client) == sid
    assert row(app, "SELECT COUNT(*) AS n FROM demo_sessions")["n"] == 1

    # after it expires, a new demo still belongs to the same visitor
    row(app, "UPDATE students SET demo_expires_at = NOW() - INTERVAL '1 hour' WHERE id=%s RETURNING id", (sid,))
    client.post("/logout")
    again = _start(client)
    assert again != sid
    visitors = row(app, "SELECT COUNT(DISTINCT demo_visitor) AS n FROM students WHERE is_demo")
    assert visitors["n"] <= 1


def test_real_students_cannot_reset(app, client):
    from test_new_features import register
    register(client, email="real@example.edu")
    mark_email_verified("real@example.edu")
    assert client.post("/demo/reset").status_code == 404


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
