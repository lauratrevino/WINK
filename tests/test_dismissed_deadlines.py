from datetime import date, timedelta

from tests.test_new_features import register
from wink.extensions import db_cursor
from wink.services import deadlines as dl
from wink.services.insights import get_deadline_followthrough
from wink.services.progress import get_progress_summary


def _add(sid, title, days, **extra):
    with db_cursor(commit=True) as cur:
        cur.execute("""INSERT INTO deadlines (student_id, course, title, due_date, status)
                       VALUES (%s, 'BIO 101', %s, %s, %s) RETURNING id""",
                    (sid, title, date.today() + timedelta(days=days), extra.get("status", "detected")))
        return cur.fetchone()["id"]


def _sid():
    with db_cursor() as cur:
        cur.execute("SELECT id FROM students ORDER BY id DESC LIMIT 1")
        return cur.fetchone()["id"]


def test_dismissed_deadlines_are_not_counted(client, app):
    register(client)
    with app.app_context():
        sid = _sid()
        with db_cursor(commit=True) as cur:
            cur.execute("UPDATE students SET is_admin=FALSE WHERE id=%s", (sid,))
        _add(sid, "Kept past", -5)
        _add(sid, "Dismissed past", -5, status="superseded")
        _add(sid, "Dismissed next", 2, status="superseded")
        completion = get_progress_summary(sid)["completion"]
        assert completion["total"] == 1
        assert dl.get_upcoming_deadlines(sid, days_ahead=7) == []
        assert dl.detect_deadline_conflicts(sid) == []
        assert "Dismissed" not in dl.build_deadlines_context(sid)
        with db_cursor() as cur:
            assert get_deadline_followthrough(cur)[sid]["past_due"] == 1


def test_restore_original_undoes_a_correction(client, app):
    register(client)
    with app.app_context():
        sid = _sid()
        did = _add(sid, "Essay 1", 4)
        original = date.today() + timedelta(days=4)
        dl.set_deadline_status(did, sid, "corrected", title="Essay one", due_date=(original + timedelta(days=3)).isoformat())
        dl.set_deadline_status(did, sid, "corrected", due_date=(original + timedelta(days=6)).isoformat())
        back = dl.set_deadline_status(did, sid, "detected")
        assert (back["title"], back["due_date"]) == ("Essay 1", original)


def test_busy_stretch_does_not_chain_a_whole_semester(client, app):
    register(client)
    with app.app_context():
        sid = _sid()
        for n in range(12):
            _add(sid, f"Weekly {n}", 1 + n * 4)
        assert dl.detect_deadline_conflicts(sid, window_days=5, min_items=3) == []


def test_monthly_repeat_keeps_the_day_of_month():
    got = dl._expand_recurrence(date(2027, 1, 31), "monthly", date(2027, 4, 30))
    assert got == [date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31), date(2027, 4, 30)]
