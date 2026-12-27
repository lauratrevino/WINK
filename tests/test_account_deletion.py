import os

from wink import config
from wink.extensions import db_cursor
from wink.services.analytics import anonymize_student_record
from tests.test_new_features import register


def test_deleting_an_account_removes_content_and_files(client):
    register(client, email="gone@example.edu")
    with client.application.app_context():
        with db_cursor(commit=True) as cur:
            cur.execute("SELECT id FROM students WHERE email=%s", ("gone@example.edu",))
            sid = cur.fetchone()["id"]
            cur.execute("""INSERT INTO documents(student_id, filename, orig_name, course, content)
                           VALUES (%s, 'a.txt', 'a.txt', 'BIOL 1', 'My name is Sam')""", (sid,))
            cur.execute("INSERT INTO conversations(student_id, messages) VALUES (%s, '[]')", (sid,))
            cur.execute("""INSERT INTO events(student_id, event_type, payload)
                           VALUES (%s, 'file_uploaded', '{"name": "Sam essay.docx"}')""", (sid,))
        folder = os.path.join(config.UPLOAD_FOLDER, str(sid))
        os.makedirs(folder, exist_ok=True)
        open(os.path.join(folder, "a.txt"), "w").close()

        assert anonymize_student_record(sid)

        with db_cursor() as cur:
            for table in ("documents", "conversations"):
                cur.execute(f"SELECT COUNT(*) AS n FROM {table} WHERE student_id=%s", (sid,))
                assert cur.fetchone()["n"] == 0
            cur.execute("SELECT COUNT(*) AS n FROM events WHERE student_id=%s AND payload <> '{}'", (sid,))
            assert cur.fetchone()["n"] == 0
        assert not os.path.exists(folder)


def test_full_conversation_export_is_off_by_default():
    assert config.ALLOW_FULL_EXPORT is False
