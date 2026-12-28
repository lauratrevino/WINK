"""Starting a new semester: last term's files move to Past courses."""
import json
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from ..extensions import db_cursor
from .analytics import student_zone


def term_of(uploaded):
    """(name, last day) of the term a file uploaded on this date belongs to.

    Fall ends December 31, Spring May 31 and Summer August 15. Files added in
    late December are for Spring, and files added from mid-May for Summer.
    """
    y, md = uploaded.year, (uploaded.month, uploaded.day)
    if md >= (12, 15):
        y, season = y + 1, "Spring"
    elif md < (5, 15):
        season = "Spring"
    elif md < (8, 1):
        season = "Summer"
    else:
        season = "Fall"
    last = {"Spring": (5, 31), "Summer": (8, 15), "Fall": (12, 31)}[season]
    return f"{season} {y}", date(y, *last)


def _files(cur, student_id, zone):
    """The student's current files as (id, term name, term's last day)."""
    cur.execute("""SELECT id, (uploaded_at AT TIME ZONE 'UTC') AT TIME ZONE %s AS at
                   FROM documents WHERE student_id=%s""", (zone, student_id))
    return [(r["id"], *term_of(r["at"] or datetime.now())) for r in cur.fetchall()]


def _summary(cur, student_id, zone, ids, label, until=None):
    """Numbers for one term: its files, and activity since the last term ended.

    `until` is when the term ended, as a UTC time. None means it is still going.
    """
    cur.execute("SELECT MAX(ended_at) AS at FROM semester_history WHERE student_id=%s", (student_id,))
    args = {"sid": student_id, "zone": zone, "since": cur.fetchone()["at"], "until": until, "ids": ids}
    window = """(%(since)s::timestamp IS NULL OR {0} > %(since)s)
                AND (%(until)s::timestamp IS NULL OR {0} <= %(until)s)"""
    cur.execute("SELECT DISTINCT course FROM documents WHERE id = ANY(%(ids)s) ORDER BY course", args)
    courses = [r["course"] for r in cur.fetchall() if r["course"]]
    cur.execute("""SELECT course,
                   COUNT(*) FILTER (WHERE completed) AS completed,
                   COUNT(*) FILTER (WHERE completed AND completed_at IS NOT NULL
                       AND ((completed_at AT TIME ZONE 'UTC') AT TIME ZONE %(zone)s)::date <= due_date) AS on_time,
                   COUNT(*) FILTER (WHERE completed IS NOT TRUE
                       AND due_date < (NOW() AT TIME ZONE %(zone)s)::date) AS missed
                   FROM deadlines WHERE student_id=%(sid)s AND due_date IS NOT NULL
                   AND status IS DISTINCT FROM 'superseded' AND document_id = ANY(%(ids)s)
                   GROUP BY course""", args)
    rows = cur.fetchall()
    cur.execute("""SELECT COUNT(*) FILTER (WHERE event_type='question_asked') AS questions,
                   COUNT(DISTINCT ((created_at AT TIME ZONE 'UTC') AT TIME ZONE %(zone)s)::date) AS active_days
                   FROM events WHERE student_id=%(sid)s AND """ + window.format("created_at"), args)
    activity = cur.fetchone()
    cur.execute("""SELECT COUNT(*) AS n FROM practice_questions WHERE student_id=%(sid)s
                   AND last_attempted_at IS NOT NULL AND """ + window.format("last_attempted_at"), args)
    practiced = cur.fetchone()["n"]
    return {
        "label": label,
        "courses": ", ".join(courses),
        "completed": sum(r["completed"] for r in rows),
        "on_time": sum(r["on_time"] for r in rows),
        "missed": sum(r["missed"] for r in rows),
        "missed_by_course": {r["course"]: r["missed"] for r in rows if r["missed"]},
        "questions": activity["questions"],
        "active_days": activity["active_days"],
        "practiced": practiced,
    }


def _close(cur, student_id, zone, ids, label, until=None):
    """Saves a term's results and moves its files to Past courses."""
    summary = _summary(cur, student_id, zone, ids, label, until)
    summary["missed_by_course"] = json.dumps(summary["missed_by_course"])
    cur.execute("""INSERT INTO semester_history(student_id, label, courses, completed, on_time, missed,
                       missed_by_course, questions, active_days, practiced, ended_at)
                   VALUES(%(sid)s, %(label)s, %(courses)s, %(completed)s, %(on_time)s, %(missed)s,
                       %(missed_by_course)s, %(questions)s, %(active_days)s, %(practiced)s,
                       COALESCE(%(until)s, NOW()))""", dict(summary, sid=student_id, until=until))
    cur.execute("""INSERT INTO past_documents(student_id, filename, orig_name, course, uploaded_at)
                   SELECT student_id, filename, orig_name, course, uploaded_at
                   FROM documents WHERE id = ANY(%s)""", (ids,))
    cur.execute("UPDATE deadlines SET document_id=NULL WHERE completed IS TRUE AND document_id = ANY(%s)", (ids,))
    # Removing the documents also removes their open deadlines and search text.
    cur.execute("DELETE FROM documents WHERE id = ANY(%s)", (ids,))


def _lock(cur, student_id):
    """Stops two requests from closing the same term twice."""
    cur.execute("SELECT id FROM students WHERE id=%s FOR UPDATE", (student_id,))


def roll_over(student_id, today=None):
    """Closes every term that has ended. Returns how many files moved."""
    with db_cursor(commit=True) as cur:
        _lock(cur, student_id)
        zone = student_zone(cur, student_id)
        today = today or datetime.now(ZoneInfo(zone)).date()
        ended = {}
        for doc_id, label, last in _files(cur, student_id, zone):
            if today > last:
                ended.setdefault((last, label), []).append(doc_id)
        for (last, label), ids in sorted(ended.items()):
            midnight = datetime.combine(last + timedelta(days=1), time(), ZoneInfo(zone))
            _close(cur, student_id, zone, ids, label, midnight.astimezone(timezone.utc).replace(tzinfo=None))
    return sum(len(ids) for ids in ended.values())


def _common_term(files):
    return Counter(label for _, label, _ in files).most_common(1)[0][0]


def semester_history(student_id):
    """Finished semesters, newest first, with the current one on top."""
    with db_cursor() as cur:
        cur.execute("SELECT * FROM semester_history WHERE student_id=%s ORDER BY ended_at DESC", (student_id,))
        rows = [dict(r) for r in cur.fetchall()]
        zone = student_zone(cur, student_id)
        files = _files(cur, student_id, zone)
        if files:
            ids = [f[0] for f in files]
            rows.insert(0, _summary(cur, student_id, zone, ids, _common_term(files) + " (so far)"))
    return rows


def missed_from_past(cur, student_id):
    """Missed deadlines from finished semesters, by course."""
    cur.execute("SELECT missed_by_course FROM semester_history WHERE student_id=%s", (student_id,))
    total = Counter()
    for r in cur.fetchall():
        total.update(json.loads(r["missed_by_course"]))
    return total


def start_new_semester(student_id):
    """Moves every current file to Past courses and returns how many moved.

    Open syllabus deadlines go with the files. Finished ones stay as history,
    as do personal calendar items, chats, grades and practice questions.
    """
    with db_cursor(commit=True) as cur:
        _lock(cur, student_id)
        zone = student_zone(cur, student_id)
        files = _files(cur, student_id, zone)
        if files:
            _close(cur, student_id, zone, [f[0] for f in files], _common_term(files))
    return len(files)


def past_documents(student_id):
    with db_cursor() as cur:
        cur.execute("""SELECT id, orig_name, course, archived_at FROM past_documents
                       WHERE student_id=%s ORDER BY archived_at DESC, course, orig_name""", (student_id,))
        return [dict(r) for r in cur.fetchall()]
