import io
import os
import zipfile

from wink import config
from wink.extensions import get_db

from conftest import mark_email_verified

PASSWORD = "Str0ng!Passw0rd#9"


def _register(client, email):
    client.post("/register", data={
        "email": email, "password": PASSWORD, "first_name": "A", "last_name": "B",
        "classification": "Freshman", "major": "Computer Science", "university": "Adelphi University",
        "terms_agree": "on", "age_confirm": "on"})
    mark_email_verified(email)


def _count(app, query):
    with app.app_context():
        cur = get_db().cursor()
        cur.execute(query)
        return cur.fetchone()["n"]


def test_archive_then_erase_leaves_only_admin_and_demo(app, client, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "UPLOAD_FOLDER", str(tmp_path))
    _register(app.test_client(), "student@example.edu")
    _register(client, "admin@example.edu")
    client.post("/login", data={"email": "admin@example.edu", "password": PASSWORD})
    os.makedirs(tmp_path / "global")
    (tmp_path / "global" / "shared.txt").write_text("shared")
    with app.app_context():
        conn = get_db(); cur = conn.cursor()
        cur.execute("INSERT INTO documents(student_id,filename,orig_name,course) VALUES(NULL,'shared.txt','shared.txt','All')")
        cur.execute("INSERT INTO waitlist(email) VALUES('wait@example.com') ON CONFLICT DO NOTHING")
        conn.commit()
    assert _count(app, "SELECT COUNT(*) n FROM students") == 2

    assert client.post("/admin-archive/erase", data={"confirm": "ERASE WINK"}).status_code == 400

    r = client.post("/admin-archive/download")
    assert r.status_code == 200
    z = zipfile.ZipFile(io.BytesIO(r.data))
    assert "uploaded_files/global/shared.txt" in z.namelist()
    students = z.read("spreadsheets/students.csv").decode("utf-8-sig")
    assert "student@example.edu" in students and "password_hash" not in students
    assert "spreadsheets/lti_key.csv" not in z.namelist()

    assert client.post("/admin-archive/erase", data={"confirm": "nope"}).status_code == 400
    assert client.post("/admin-archive/erase", data={"confirm": "ERASE WINK"}).status_code == 200
    assert _count(app, "SELECT COUNT(*) n FROM students") == 1
    for table in ("documents", "waitlist", "events", "conversations", "deadlines"):
        assert _count(app, f"SELECT COUNT(*) n FROM {table}") == 0
    assert os.listdir(tmp_path) == []

    demo = app.test_client()
    assert demo.post("/demo/start").status_code in (200, 302)
    assert _count(app, "SELECT COUNT(*) n FROM deadlines") > 0
    assert demo.get("/dashboard").status_code == 200


def test_archive_is_admin_only(app, client):
    _register(client, "student@example.edu")
    client.post("/login", data={"email": "student@example.edu", "password": PASSWORD})
    assert client.post("/admin-archive/download").status_code != 200
    assert client.post("/admin-archive/erase", data={"confirm": "ERASE WINK"}).status_code != 200
    assert _count(app, "SELECT COUNT(*) n FROM students") == 1
