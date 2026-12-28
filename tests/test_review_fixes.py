import io

from wink import config
from wink.extensions import db_cursor
from wink.services.documents import read_status

from conftest import mark_email_verified
from test_new_features import register

SECRET = {"X-WINK-Cron-Secret": "test-secret"}


def row(app, sql, args=()):
    with app.app_context(), db_cursor(commit=True) as cur:
        cur.execute(sql, args)
        return cur.fetchone()


def test_read_status():
    assert read_status("") == read_status("[Image file: a.png]") == "failed"
    assert read_status("text\n[Document truncated at 200,000 characters]") == "partial"
    assert read_status("Week 1 reading") == "ok"


def test_unreadable_replacement_keeps_the_earlier_copy(app, client):
    register(client, email="doc@example.edu")
    mark_email_verified("doc@example.edu")

    def upload(data):
        return client.post("/upload", data={"file": (io.BytesIO(data), "plan.txt"), "course": "CS",
                                                 "crn": "1", "doc_type": "other"},
                           content_type="multipart/form-data")

    assert upload(b"Week 1 reading").status_code == 200
    assert upload(b"   ").status_code == 400
    assert row(app, "SELECT content FROM documents")["content"] == "Week 1 reading"
    second = upload(b"Week 2 reading")
    assert second.status_code == 200 and second.get_json()["replaced"]
    assert row(app, "SELECT COUNT(*) AS n FROM documents")["n"] == 1


def test_old_deleted_chat_leaves_the_answer_log_too(app, client, monkeypatch):
    register(client, email="chat@example.edu")
    sid = row(app, "SELECT id FROM students")["id"]
    old = row(app, """INSERT INTO conversations(student_id, deleted_at)
                      VALUES(%s, NOW() - INTERVAL '7 months') RETURNING id""", (sid,))["id"]
    kept = row(app, "INSERT INTO conversations(student_id) VALUES(%s) RETURNING id", (sid,))["id"]
    for conversation, question in ((old, "old question"), (kept, "new question")):
        row(app, """INSERT INTO answer_logs(student_id, conversation_id, question, model, retrieval_backend)
                    VALUES(%s,%s,%s,'m','k') RETURNING id""", (sid, conversation, question))
        row(app, """INSERT INTO events(student_id, event_type, payload)
                    VALUES(%s,'question_asked', json_build_object('q', %s::text)::text) RETURNING id""",
            (sid, question))
    monkeypatch.setattr(config, "CRON_SECRET", "test-secret")

    assert client.post("/purge-deleted-conversations", headers=SECRET).status_code == 200
    assert row(app, "SELECT string_agg(question, ',') AS q FROM answer_logs")["q"] == "new question"
    assert row(app, """SELECT string_agg(payload, '') AS p FROM events
                       WHERE event_type='question_asked'""")["p"] == '{}{"q" : "new question"}'
