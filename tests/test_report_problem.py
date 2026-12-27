import io



def register(client, email="student@utep.edu"):
    from conftest import mark_email_verified
    resp = client.post("/register", data={
        "email": email, "password": "password123",
        "first_name": "Ada", "last_name": "Lovelace",
        "classification": "Senior", "major": "Computer Science", "university": "University of Texas at El Paso",
        "terms_agree": "on", "research_agree": "on", "age_confirm": "on",
    })
    mark_email_verified(email)
    return resp


from wink.extensions import db_cursor


def test_report_is_saved(app, client):
    register(client)
    assert client.post("/report-problem", json={"message": "  "}).status_code == 400
    assert client.post("/report-problem", json={"message": "Calendar is blank"}).status_code == 200
    with app.app_context(), db_cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM events WHERE event_type='problem_report'")
        assert cur.fetchone()["n"] >= 1


def test_report_requires_sign_in(client):
    assert client.post("/report-problem", json={"message": "broken"}).status_code != 200
