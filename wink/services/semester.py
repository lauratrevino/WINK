"""Starting a new semester: last term's files move to Past courses."""
import json
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from ..extensions import db_cursor
from .analytics import student_zone


def term_of(uploaded):
    """(name, last day) of the term a file uploaded on this date belongs to.

    Fall ends December 31, Spring May 31 and Summer August 15. Files added from
    mid-December are for Spring, from mid-May for Summer, and from mid-July for
    Fall.
    """
    y, md = uploaded.year, (uploaded.month, uploaded.day)
    if md >= (12, 15):
        y, season = y + 1, "Spring"
    elif md < (5, 15):
        season = "Spring"
    elif md < (7, 15):
        season = "Summer"
    else:
        season = "Fall"
    last = {"Spring": (5, 31), "Summer": (8, 15), "Fall": (12, 31)}[season]
    return f"{season} {y}", date(y, *last)


def term_of_due(due):
    """(name, last day) of the term a due date falls in."""
    md = (due.month, due.day)
    season, last = (("Spring", (5, 31)) if md <= (5, 31) else
                    ("Summer", (8, 15)) if md <= (8, 15) else ("Fall", (12, 31)))
    return f"{season} {due.year}", date(due.year, *last)


def _files(cur, student_id, zone):
    """The student's current files as (id, term name, term's last day).

    A file stays current while it still has due dates ahead of its upload term,
    so a syllabus posted early is not filed away as classes start. Dates more
    than 300 days after the upload are treated as misreadings.
    """
    cur.execute("""SELECT d.id, (d.uploaded_at AT TIME ZONE 'UTC') AT TIME ZONE %s AS at,
                   MAX(dl.due_date) FILTER (WHERE dl.due_date <= d.uploaded_at::date + 300
                       AND dl.status IS DISTINCT FROM 'superseded') AS last_due
                   FROM documents d LEFT JOIN deadlines dl ON dl.document_id = d.id
                   WHERE d.student_id=%s GROUP BY d.id""", (zone, student_id))
    files = []
    for r in cur.fetchall():
        at = r["at"] or datetime.now()
        terms = [term_of(at)]
        if r["last_due"]:
            terms.append(term_of_due(r["last_due"]))
            # A file added in late December whose dates end that month is
            # this fall's, not next spring's.
            if at.month == 12 and r["last_due"] <= date(at.year, 12, 31):
                del terms[0]
        files.append((r["id"], *max(terms, key=lambda t: t[1])))
    return files


def _loose(cur, student_id):
    """Finished deadlines whose file was deleted, not yet counted in a semester."""
    cur.execute("""SELECT id, due_date FROM deadlines WHERE student_id=%s AND document_id IS NULL
                   AND completed IS TRUE AND closed IS NOT TRUE AND is_personal IS NOT TRUE
                   AND due_date IS NOT NULL AND status IS DISTINCT FROM 'superseded'""", (student_id,))
    return [(r["id"], *term_of_due(r["due_date"])) for r in cur.fetchall()]


def _summary(cur, student_id, zone, ids, loose, label, until=None):
    """Numbers for one term: its files, and activity since the last term ended.

    `until` is when the term ended, as a UTC time. None means it is still going.
    """
    cur.execute("SELECT MAX(ended_at) AS at FROM semester_history WHERE student_id=%s", (student_id,))
    args = {"sid": student_id, "zone": zone, "since": cur.fetchone()["at"], "until": until, "ids": ids, "loose": loose}
    window = """(%(since)s::timestamp IS NULL OR {0} > %(since)s)
                AND (%(until)s::timestamp IS NULL OR {0} <= %(until)s)"""
    cur.execute("""SELECT course FROM documents WHERE id = ANY(%(ids)s)
                   UNION SELECT course FROM deadlines WHERE id = ANY(%(loose)s) ORDER BY course""", args)
    courses = [r["course"] for r in cur.fetchall() if r["course"]]
    cur.execute("""SELECT course,
                   COUNT(*) FILTER (WHERE completed) AS completed,
                   COUNT(*) FILTER (WHERE completed AND completed_at IS NOT NULL
                       AND ((completed_at AT TIME ZONE 'UTC') AT TIME ZONE %(zone)s)::date <= due_date) AS on_time,
                   COUNT(*) FILTER (WHERE completed IS NOT TRUE
                       AND due_date < (NOW() AT TIME ZONE %(zone)s)::date) AS missed
                   FROM deadlines WHERE student_id=%(sid)s AND due_date IS NOT NULL
                   AND status IS DISTINCT FROM 'superseded'
                   AND (document_id = ANY(%(ids)s) OR id = ANY(%(loose)s))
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


def _close(cur, student_id, zone, ids, loose, label, until=None):
    """Saves a term's results and moves its files to Past courses."""
    summary = _summary(cur, student_id, zone, ids, loose, label, until)
    summary["missed_by_course"] = json.dumps(summary["missed_by_course"])
    cur.execute("""INSERT INTO semester_history(student_id, label, courses, completed, on_time, missed,
                       missed_by_course, questions, active_days, practiced, ended_at)
                   VALUES(%(sid)s, %(label)s, %(courses)s, %(completed)s, %(on_time)s, %(missed)s,
                       %(missed_by_course)s, %(questions)s, %(active_days)s, %(practiced)s,
                       COALESCE(%(until)s, NOW()))""", dict(summary, sid=student_id, until=until))
    cur.execute("""INSERT INTO past_documents(student_id, filename, orig_name, course, uploaded_at)
                   SELECT student_id, filename, orig_name, course, uploaded_at
                   FROM documents WHERE id = ANY(%s)""", (ids,))
    cur.execute("""UPDATE deadlines SET document_id=NULL, closed=TRUE
                   WHERE completed IS TRUE AND (document_id = ANY(%s) OR id = ANY(%s))""", (ids, loose))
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
        for kind, rows in enumerate((_files(cur, student_id, zone), _loose(cur, student_id))):
            for row_id, label, last in rows:
                if today > last:
                    ended.setdefault((last, label), ([], []))[kind].append(row_id)
        for (last, label), (ids, loose) in sorted(ended.items()):
            midnight = datetime.combine(last + timedelta(days=1), time(), ZoneInfo(zone))
            _close(cur, student_id, zone, ids, loose, label,
                   midnight.astimezone(timezone.utc).replace(tzinfo=None))
    return sum(len(ids) for ids, _ in ended.values())


def _common_term(files):
    return Counter(label for _, label, _ in files).most_common(1)[0][0]


def semester_history(student_id):
    """Finished semesters, newest first, with the current one on top."""
    with db_cursor() as cur:
        cur.execute("SELECT * FROM semester_history WHERE student_id=%s ORDER BY ended_at DESC", (student_id,))
        rows = [dict(r) for r in cur.fetchall()]
        zone = student_zone(cur, student_id)
        files, loose = _files(cur, student_id, zone), _loose(cur, student_id)
        if files or loose:
            rows.insert(0, _summary(cur, student_id, zone, [f[0] for f in files], [d[0] for d in loose],
                                    _common_term(files or loose) + " (so far)"))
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
            _close(cur, student_id, zone, [f[0] for f in files], [d[0] for d in _loose(cur, student_id)],
                   _common_term(files))
    return len(files)


def past_documents(student_id):
    with db_cursor() as cur:
        cur.execute("""SELECT id, orig_name, course, archived_at FROM past_documents
                       WHERE student_id=%s ORDER BY archived_at DESC, course, orig_name""", (student_id,))
        return [dict(r) for r in cur.fetchall()]
