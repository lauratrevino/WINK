from datetime import date, timedelta

import wink.blueprints.calendar as calendar_bp
from wink.extensions import db_cursor

from test_new_features import register

SECRET = {"X-WINK-Cron-Secret": "test-secret"}


def student(app):
    with app.app_context(), db_cursor() as cur:
        cur.execute("SELECT * FROM students WHERE email='pick@example.edu'")
        return cur.fetchone()


def add_deadline(app, sid):
    with app.app_context(), db_cursor(commit=True) as cur:
        cur.execute("""INSERT INTO deadlines(student_id, course, title, due_date)
                       VALUES(%s,'CS 2302','Quiz',%s)""", (sid, date.today() + timedelta(days=1)))


def capture(monkeypatch):
    sent = []
    monkeypatch.setattr(calendar_bp, "send_email", lambda to, subject, body: sent.append(body) or True)
    monkeypatch.setattr(calendar_bp.config, "CRON_SECRET", "test-secret")
    return sent


def test_off_until_chosen_and_can_be_turned_off(app, client, monkeypatch):
    register(client, email="pick@example.edu")
    sid = student(app)["id"]
    add_deadline(app, sid)
    sent = capture(monkeypatch)

    client.post("/send-deadline-reminders", headers=SECRET)
    assert sent == []

    assert client.post("/email-preferences", json={"reminders": True, "digest": False}).status_code == 200
    assert student(app)["email_reminders"] and not student(app)["email_digest"]
    client.post("/send-deadline-reminders", headers=SECRET)
    assert len(sent) == 1 and "/email-off/" in sent[0]

    link = "/email-off/" + sent[0].split("/email-off/")[1].strip()
    signed_out = app.test_client()
    assert signed_out.get(link).status_code == 200
    assert student(app)["email_reminders"]  # opening the link changes nothing
    assert signed_out.post(link).status_code == 200
    assert not student(app)["email_reminders"]
    assert signed_out.post("/email-off/forged").status_code == 404


def test_dashboard_shows_the_choices(client):
    register(client, email="pick@example.edu")
    page = client.get("/dashboard").data
    assert b'id="email-reminders"' in page and b'id="email-digest"' in page
    assert b'name="email_opt_in"' in client.application.test_client().get("/register").data
