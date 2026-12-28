import io

from conftest import mark_email_verified
from test_new_features import register
from test_review_fixes import row


def test_new_semester_moves_files_and_keeps_history(app, client):
    register(client, email="term@example.edu")
    mark_email_verified("term@example.edu")
    client.post("/upload", data={"file": (io.BytesIO(b"Week 1 reading"), "plan.txt"), "course": "CS",
                                 "crn": "1", "doc_type": "syllabus"}, content_type="multipart/form-data")
    ids = row(app, "SELECT id AS doc, student_id AS sid FROM documents")
    for title, done in (("done quiz", True), ("open quiz", False), ("missed quiz", False)):
        days = -5 if title == "missed quiz" else 5
        row(app, """INSERT INTO deadlines(student_id, document_id, course, title, due_date, completed)
                    VALUES(%s,%s,'CS',%s,CURRENT_DATE+%s,%s) RETURNING id""", (ids["sid"], ids["doc"], title, days, done))

    assert client.post("/new-semester", json={}).get_json()["moved"] == 1
    assert row(app, "SELECT COUNT(*) AS n FROM documents")["n"] == 0
    assert row(app, "SELECT string_agg(title, ',') AS t FROM deadlines")["t"] == "done quiz"
    assert b"Past courses (1 file)" in client.get("/documents").data

    saved = row(app, "SELECT courses, completed, missed FROM semester_history")
    assert (saved["courses"], saved["completed"], saved["missed"]) == ("CS", 1, 1)
    assert b"My History" in client.get("/progress-page").data
    progress = client.get("/progress-data").get_json()
    assert (progress["completion"]["completed"], progress["completion"]["total"]) == (1, 2)
    assert (progress["by_course"][0]["completed"], progress["by_course"][0]["total"]) == (1, 2)
    assert client.post("/new-semester", json={}).get_json()["moved"] == 0
    assert row(app, "SELECT COUNT(*) AS n FROM semester_history")["n"] == 1

    past = row(app, "SELECT id FROM past_documents")["id"]
    assert client.get(f"/past-documents/{past}/file").data == b"Week 1 reading"
    stranger = app.test_client()
    register(stranger, email="other@example.edu")
    assert stranger.get(f"/past-documents/{past}/file").status_code == 404
    assert stranger.post("/delete-past-file", json={"doc_id": past}).status_code == 404
    assert client.post("/delete-past-file", json={"doc_id": past}).status_code == 200
    assert row(app, "SELECT COUNT(*) AS n FROM past_documents")["n"] == 0


def test_ended_term_closes_itself(app, client):
    register(client, email="auto@example.edu")
    mark_email_verified("auto@example.edu")
    for name, course in (("old.txt", "CS"), ("new.txt", "BIO")):
        client.post("/upload", data={"file": (io.BytesIO(b"text"), name), "course": course,
                                     "crn": "1", "doc_type": "syllabus"}, content_type="multipart/form-data")
    old = row(app, "UPDATE documents SET uploaded_at='2025-09-01' WHERE orig_name='old.txt' RETURNING id, student_id")
    row(app, """INSERT INTO deadlines(student_id, document_id, course, title, due_date)
                VALUES(%s,%s,'CS','missed','2025-10-01') RETURNING id""", (old["student_id"], old["id"]))
    with client.session_transaction() as session:
        session.pop("terms_closed", None)

    assert client.get("/documents").status_code == 200
    assert row(app, "SELECT orig_name FROM documents")["orig_name"] == "new.txt"
    saved = row(app, "SELECT label, courses, missed FROM semester_history")
    assert (saved["label"], saved["courses"], saved["missed"]) == ("Fall 2025", "CS", 1)
    assert row(app, "SELECT COUNT(*) AS n FROM past_documents")["n"] == 1


def test_term_dates():
    from datetime import date

    from wink.services.semester import term_of
    assert term_of(date(2026, 9, 1)) == ("Fall 2026", date(2026, 12, 31))
    assert term_of(date(2026, 12, 20)) == ("Spring 2027", date(2027, 5, 31))
    assert term_of(date(2027, 1, 15)) == ("Spring 2027", date(2027, 5, 31))
    assert term_of(date(2027, 5, 20)) == ("Summer 2027", date(2027, 8, 15))
    assert term_of(date(2027, 7, 20)) == ("Fall 2027", date(2027, 12, 31))


def _student(app, client, email):
    register(client, email=email)
    mark_email_verified(email)

    def upload(text, name="plan.txt"):
        client.post("/upload", data={"file": (io.BytesIO(text), name), "course": "CS", "crn": "1",
                                     "doc_type": "syllabus"}, content_type="multipart/form-data")
        return row(app, "SELECT id, student_id FROM documents WHERE orig_name=%s", (name,))
    return upload


def _add(app, doc, title, days, done):
    row(app, """INSERT INTO deadlines(student_id, document_id, course, title, due_date, completed, completed_at)
                VALUES(%s,%s,'CS',%s,CURRENT_DATE+%s,%s,NOW()) RETURNING id""",
        (doc["student_id"], doc["id"], title, days, done))


def _count(app, where="TRUE"):
    return row(app, f"SELECT COUNT(*) AS n FROM deadlines WHERE {where}")["n"]


def test_finished_work_survives_replace_delete_and_reread(app, client):
    upload = _student(app, client, "keep@example.edu")
    doc = upload(b"v1")
    _add(app, doc, "Quiz 1", 5, True)
    due = row(app, "SELECT due_date FROM deadlines")["due_date"].isoformat()
    new = upload(b"v2")
    assert _count(app, f"completed AND document_id={new['id']}") == 1

    from wink.services.deadlines import insert_deadlines
    again = [{"title": "Quiz 1 due", "due_date": due}, {"title": "Quiz 2", "due_date": due}]
    with app.app_context():
        insert_deadlines(new["student_id"], new["id"], "CS", again)
    assert (_count(app), _count(app, "completed")) == (2, 1)

    client.post("/delete-file", json={"doc_id": new["id"]})
    assert (_count(app), _count(app, "completed AND document_id IS NULL")) == (1, 1)
    assert client.get("/progress-data").get_json()["completion"]["completed"] == 1

    third = upload(b"v3", "plan2.txt")
    with app.app_context():
        insert_deadlines(third["student_id"], third["id"], "CS", again[:1])
    assert (_count(app), _count(app, f"completed AND document_id={third['id']}")) == (1, 1)


def test_deleted_file_work_is_counted_when_the_term_ends(app, client):
    upload = _student(app, client, "loose@example.edu")
    doc = upload(b"v1")
    _add(app, doc, "Quiz 1", 0, True)
    row(app, "UPDATE deadlines SET due_date='2025-10-01' RETURNING id")
    client.post("/delete-file", json={"doc_id": doc["id"]})

    from wink.services.semester import roll_over
    with app.app_context():
        roll_over(doc["student_id"])
        roll_over(doc["student_id"])
    saved = row(app, "SELECT label, completed, courses FROM semester_history")
    assert (saved["label"], saved["completed"], saved["courses"]) == ("Fall 2025", 1, "CS")
    assert row(app, "SELECT COUNT(*) AS n FROM semester_history")["n"] == 1


def test_early_syllabus_with_dates_ahead_stays(app, client):
    upload = _student(app, client, "early@example.edu")
    doc = upload(b"v1")
    row(app, "UPDATE documents SET uploaded_at='2026-12-01' RETURNING id")
    _add(app, doc, "Final", 0, False)
    row(app, "UPDATE deadlines SET due_date='2027-05-10' RETURNING id")

    from datetime import date

    from wink.services.semester import roll_over
    with app.app_context():
        assert roll_over(doc["student_id"], today=date(2027, 1, 20)) == 0
        assert roll_over(doc["student_id"], today=date(2027, 6, 1)) == 1
    assert row(app, "SELECT label FROM semester_history")["label"] == "Spring 2027"


def test_fall_file_added_in_late_december_is_labelled_fall(app, client):
    upload = _student(app, client, "late@example.edu")
    doc = upload(b"v1")
    row(app, "UPDATE documents SET uploaded_at='2026-12-27 18:00' RETURNING id")
    _add(app, doc, "Final", 0, True)
    row(app, "UPDATE deadlines SET due_date='2026-12-10' RETURNING id")
    client.post("/new-semester", json={})
    assert row(app, "SELECT label FROM semester_history")["label"] == "Fall 2026"


def test_progress_page_uses_the_real_course_colors(app, client):
    from wink.services.course_colors import WINK_COURSE_COLOR_PALETTE
    _student(app, client, "color@example.edu")
    page = client.get("/progress-page").data.decode()
    for i, color in enumerate(WINK_COURSE_COLOR_PALETTE):
        assert f".course-color-{i}{{background:{color}}}" in page


def test_demo_shows_a_past_semester_with_its_own_classes(app, client):
    client.post("/demo/start")
    past = row(app, "SELECT courses, completed, missed FROM semester_history")
    assert "PSYC 1301" in past["courses"] and past["completed"] > 30 and past["missed"] > 0
    classes = [c["course"] for c in client.get("/progress-data").get_json()["by_course"]]
    assert len(classes) == 5 and "PSYC 1301" not in classes
