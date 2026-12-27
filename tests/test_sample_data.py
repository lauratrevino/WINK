from wink import config
from wink.extensions import db_cursor
from wink.services.sample_data import DOMAIN, STUDENTS, seed_sample_data


def count(app, sql):
    with app.app_context(), db_cursor() as cur:
        cur.execute(sql)
        return cur.fetchone()["n"]


def test_fills_an_empty_database_once(app, client):
    with app.app_context():
        assert seed_sample_data() == len(STUDENTS)
        assert seed_sample_data() == 0
    assert count(app, "SELECT COUNT(*) AS n FROM students") == len(STUDENTS)

    client.post("/register", data={})  # pages still work with the sample data
    with client.session_transaction() as session:
        session.clear()
    with app.app_context(), db_cursor(commit=True) as cur:
        cur.execute("""INSERT INTO students(email, password_hash, first_name, last_name, classification,
                           major, is_admin, email_verified)
                       VALUES(%s,'x','A','B','Staff','-',TRUE,TRUE) RETURNING id""",
                    (config.ADMIN_EMAILS[0],))
        admin_id = cur.fetchone()["id"]
    with client.session_transaction() as session:
        session["sid"] = admin_id
    data = client.get("/analytics-data-full").get_json()
    assert data["total_students"] == len(STUDENTS)
    assert data["total_questions"] > 0 and data["total_uploads"] > 0
    assert data["conversations"] and data["conversations"][0]["email"].endswith(DOMAIN)


def test_never_adds_to_a_site_with_real_students(app):
    with app.app_context(), db_cursor(commit=True) as cur:
        cur.execute("""INSERT INTO students(email, password_hash, first_name, last_name, classification, major)
                       VALUES('real@school.edu','x','Real','Student','Freshman','Biology')""")
    with app.app_context():
        assert seed_sample_data() == 0
    assert count(app, "SELECT COUNT(*) AS n FROM students") == 1
