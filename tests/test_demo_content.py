from datetime import date

from wink.extensions import db_cursor
from wink.services.demo_content import build


def test_term_and_dates_roll_over():
    assert build(date(2026, 12, 26))["term"] == "Fall 2026"
    assert build(date(2027, 1, 17))["term"] == "Fall 2026"
    assert build(date(2027, 1, 18))["term"] == "Spring 2027"
    assert build(date(2027, 8, 22))["term"] == "Spring 2027"
    assert build(date(2027, 8, 23))["term"] == "Fall 2027"
    for day in (date(2026, 10, 1), date(2027, 3, 1), date(2028, 12, 20)):
        data = build(day)
        assert len(data["courses"]) == 5
        for course in data["courses"]:
            assert sum(w for _, w in course["weights"]) == 100
            assert len(course["due"]) >= 9 and data["term"] in course["content"]
            assert all(due >= data["start"] and (due - data["start"]).days < 130 for _, due in course["due"])


def test_demo_seeds_five_courses(app, client):
    with app.app_context(), db_cursor(commit=True) as cur:
        cur.execute("DELETE FROM rate_limits") if False else None
    assert client.post("/demo/start").status_code == 302
    with client.session_transaction() as s:
        sid = s["sid"]
    with app.app_context(), db_cursor() as cur:
        cur.execute("SELECT COUNT(DISTINCT course) n, COUNT(*) total FROM deadlines WHERE student_id=%s AND NOT COALESCE(is_personal,FALSE)", (sid,))
        row = cur.fetchone()
        assert row["n"] == 5 and row["total"] >= 45
