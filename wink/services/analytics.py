import json
import os
import secrets
import shutil
from datetime import timedelta
from statistics import median

from flask import g, has_app_context
from werkzeug.security import generate_password_hash

from .. import config
from ..errors import log_error
from ..extensions import db_cursor
from ..timeutil import resolve_student_timezone, utcnow_naive
from .activity import to_local, viewer_zone
from .pricing import estimate_cost_usd


def log_event(sid, etype, payload=None):
    if not config.DB_URL:
        return
    try:
        with db_cursor(commit=True) as cur:
            cur.execute(
                "INSERT INTO events(student_id, event_type, payload) VALUES(%s, %s, %s)",
                (sid, etype, json.dumps(payload or {}))
            )
    except Exception as e:
        log_error("services.analytics.log_event", e)


def log_token_usage(student_id, call_type, model, usage):
    if not config.DB_URL or not usage:
        return
    try:
        with db_cursor(commit=True) as cur:
            cur.execute(
                """INSERT INTO token_usage
                   (student_id, call_type, model, input_tokens, output_tokens,
                    cache_creation_input_tokens, cache_read_input_tokens, web_searches)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (student_id, call_type, model,
                 getattr(usage, "input_tokens", 0) or 0,
                 getattr(usage, "output_tokens", 0) or 0,
                 getattr(usage, "cache_creation_input_tokens", 0) or 0,
                 getattr(usage, "cache_read_input_tokens", 0) or 0,
                 getattr(getattr(usage, "server_tool_use", None), "web_search_requests", 0) or 0),
            )
    except Exception as e:
        log_error("services.analytics.log_token_usage", e)


TOKEN_SUMS = """SUM(t.input_tokens) as input_tokens, SUM(t.output_tokens) as output_tokens,
    SUM(t.cache_creation_input_tokens) as cache_creation_input_tokens,
    SUM(t.cache_read_input_tokens) as cache_read_input_tokens, SUM(t.web_searches) as web_searches"""


def _cost_of(r):
    return estimate_cost_usd(r["model"], r["input_tokens"], r["output_tokens"],
                             r["cache_creation_input_tokens"], r["cache_read_input_tokens"], r["web_searches"])


def _tokens_of(r):
    return sum(r[k] or 0 for k in ("input_tokens", "output_tokens",
                                   "cache_creation_input_tokens", "cache_read_input_tokens"))


def _usage_total(cur, joins_where=""):
    cur.execute(f"SELECT t.model, {TOKEN_SUMS} FROM token_usage t {joins_where} GROUP BY t.model")
    rows = cur.fetchall()
    return sum(_tokens_of(r) for r in rows), round(sum(_cost_of(r) for r in rows), 4)


def _get_token_usage_by_student(cur):
    cur.execute("""
        SELECT student_id, model, input_tokens, output_tokens,
               cache_creation_input_tokens, cache_read_input_tokens, web_searches
        FROM token_usage
    """)
    totals = {}
    for r in cur.fetchall():
        sid = r["student_id"]
        bucket = totals.setdefault(sid, {"tokens": 0, "cost_usd": 0.0})
        bucket["tokens"] += _tokens_of(r)
        bucket["cost_usd"] += _cost_of(r)
    for sid in totals:
        totals[sid]["cost_usd"] = round(totals[sid]["cost_usd"], 4)
    return totals


# An event's time on the clock of the student who did it (events e, students s).
LOCAL_EVENT = "(e.created_at AT TIME ZONE 'UTC') AT TIME ZONE COALESCE(NULLIF(s.timezone,''), %s)"


def student_zone(cur, student_id):
    cur.execute("SELECT timezone FROM students WHERE id=%s", (student_id,))
    return resolve_student_timezone(cur.fetchone())


def safe_payload(raw):
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return {}


def parse_conversation_messages(raw):
    if isinstance(raw, str):
        parsed = safe_payload(raw)
        return parsed if isinstance(parsed, list) else []
    return raw if isinstance(raw, list) else []


def get_questions_this_month(sid):
    if not config.DB_URL:
        return 0
    try:
        with db_cursor() as cur:
            zone = student_zone(cur, sid)
            cur.execute("""SELECT COUNT(*) as n FROM events
                           WHERE student_id=%s AND event_type='question_asked'
                           AND (created_at AT TIME ZONE 'UTC') AT TIME ZONE %s
                               >= date_trunc('month', NOW() AT TIME ZONE %s)""", (sid, zone, zone))
            return cur.fetchone()["n"]
    except Exception as e:
        log_error("services.analytics.get_questions_this_month", e); return 0


def get_wrapped_stats(sid):
    if not config.DB_URL:
        return None
    try:
        with db_cursor() as cur:
            cur.execute("SELECT COUNT(*) as n FROM events WHERE student_id=%s AND event_type='question_asked'", (sid,))
            total_questions = cur.fetchone()["n"]

            cur.execute("""SELECT course, COUNT(*) as n FROM documents WHERE student_id=%s
                           GROUP BY course ORDER BY n DESC""", (sid,))
            courses = [dict(r) for r in cur.fetchall()]

            zone = student_zone(cur, sid)
            cur.execute("""SELECT date_trunc('week', (created_at AT TIME ZONE 'UTC') AT TIME ZONE %s) as wk, COUNT(*) as n
                           FROM events WHERE student_id=%s AND event_type='question_asked'
                           GROUP BY wk ORDER BY n DESC LIMIT 1""", (zone, sid))
            busiest = cur.fetchone()
            busiest_week = {"week_start": busiest["wk"].date().isoformat(), "count": busiest["n"]} if busiest else None

            cur.execute("""SELECT to_char((created_at AT TIME ZONE 'UTC') AT TIME ZONE %s, 'Day') as dow, COUNT(*) as n
                           FROM events WHERE student_id=%s AND event_type='question_asked'
                           GROUP BY dow ORDER BY n DESC LIMIT 1""", (zone, sid))
            top_day = cur.fetchone()
            busiest_day_of_week = top_day["dow"].strip() if top_day else None

            cur.execute("SELECT COUNT(*) as n FROM practice_questions WHERE student_id=%s AND correct_streak > 0", (sid,))
            questions_mastered = cur.fetchone()["n"]

            cur.execute("""SELECT DISTINCT ((created_at AT TIME ZONE 'UTC') AT TIME ZONE %s)::date as d FROM events
                           WHERE student_id=%s AND event_type='question_asked' ORDER BY d""", (zone, sid))
            days = [r["d"] for r in cur.fetchall()]
            longest_streak, current_streak, prev = 0, 0, None
            for d in days:
                current_streak = current_streak + 1 if prev is not None and (d - prev).days == 1 else 1
                longest_streak = max(longest_streak, current_streak)
                prev = d

        return {
            "total_questions": total_questions,
            "courses": courses,
            "busiest_week": busiest_week,
            "busiest_day_of_week": busiest_day_of_week,
            "questions_mastered": questions_mastered,
            "longest_streak_days": longest_streak,
        }
    except Exception as e:
        log_error("services.analytics.get_wrapped_stats", e); return None


PAGE_LABELS = {
    "dashboard": "Dashboard", "documents": "My Documents", "calendar": "Calendar",
    "chat": "Ask WINK", "practice": "Practice", "grades": "Grades",
    "progress": "My Progress", "manual": "Help", "wrapped": "Wrapped",
    "analytics": "Analytics", "admin_hub": "Admin Hub",
}


def _estimate_from_events(rows, idle_minutes=30.0):
    """Estimate for activity recorded before time was measured in the
    browser, from one student's events in
    time order (seeded demo events already removed).

    A new session starts at a login / account creation, or after
    idle_minutes with no activity at all (students often stay signed in
    for days, so login alone would lump a whole week into one session).
    Time on a page runs from opening it until the student opens another
    page, counting every action in between (questions asked, uploads,
    ratings) up to the last action before the session ends. Time after a
    session's final action is unknown and not counted.
    """
    sessions = []
    current = None
    current_page = None
    prev_at = None
    for r in rows:
        at = r["created_at"]
        gap = (at - prev_at).total_seconds() / 60.0 if prev_at is not None else None
        starts_new = (
            current is None
            or r["event_type"] in ("login", "account_created")
            or (gap is not None and gap > idle_minutes)
        )
        if starts_new:
            current = {"start": at, "pages": {}}
            sessions.append(current)
            current_page = None
        elif current_page is not None:
            # Time between two actions belongs to whatever page the
            # student was on, so asking five questions on Ask WINK counts
            # as time on Ask WINK, not just the gap before the first one.
            current_page["minutes"] += max(0.0, gap)
        prev_at = at
        if r["event_type"] == "page_view":
            page = safe_payload(r["payload"]).get("page") or "unknown"
            current_page = current["pages"].setdefault(
                page, {"page": page, "label": PAGE_LABELS.get(page, page.title()), "visits": 0, "minutes": 0.0})
            current_page["visits"] += 1

    return [s for s in sessions if s["pages"]]


def _measured_sessions(rows, idle_minutes=30.0):
    """Sessions from the time measured in the browser. A new session starts
    after idle_minutes with no WINK page in use."""
    sessions, current, last = [], None, None
    for r in rows:
        if current is None or (r["started_at"] - last).total_seconds() > idle_minutes * 60:
            current = {"start": r["started_at"], "pages": {}}
            sessions.append(current)
            last = r["last_at"]
        last = max(last, r["last_at"])
        page = r["page"]
        entry = current["pages"].setdefault(
            page, {"page": page, "label": PAGE_LABELS.get(page, page.title()), "visits": 0, "minutes": 0.0})
        entry["visits"] += 1
        entry["minutes"] += r["seconds"] / 60.0
    return sessions


def _summarize(sessions):
    zone = viewer_zone()
    out_sessions, grand = [], {}
    for sess in sorted(sessions, key=lambda s: s["start"], reverse=True):
        pages = sorted((dict(p) for p in sess["pages"].values()), key=lambda e: e["minutes"], reverse=True)
        total = sum(e["minutes"] for e in pages)
        for e in pages:
            g = grand.setdefault(e["page"], {"page": e["page"], "label": e["label"], "visits": 0, "minutes": 0.0})
            g["visits"] += e["visits"]
            g["minutes"] += e["minutes"]
            e["minutes"] = round(e["minutes"], 1)
        out_sessions.append({
            "start": to_local(sess["start"], zone).strftime("%b %d, %Y %I:%M %p"),
            "total_minutes": round(total, 1),
            "pages": pages,
        })
    totals = sorted(grand.values(), key=lambda e: e["minutes"], reverse=True)
    raw_total = sum(e["minutes"] for e in totals)
    for e in totals:
        e["minutes"] = round(e["minutes"], 1)
    return {
        "sessions": out_sessions,
        "totals_by_page": totals,
        "grand_total_minutes": round(raw_total, 1),
        "session_count": len(out_sessions),
    }


def page_time_for(cur, student_ids, idle_minutes=30.0, until=None):
    """{student_id: time summary}. Every time figure in Analytics, the demo
    view and the export comes from here, so they always agree.

    until={student_id: time} counts only what happened up to that time."""
    ids = [i for i in student_ids if i]
    if not ids:
        return {}
    cur.execute("""SELECT student_id, page, started_at, last_at, seconds FROM active_time
                   WHERE student_id = ANY(%s) ORDER BY student_id, started_at""", (ids,))
    measured = {}
    for r in cur.fetchall():
        if until is not None:
            left = (until[r["student_id"]] - r["started_at"]).total_seconds()
            if left <= 0:
                continue
            r = dict(r, seconds=min(r["seconds"], left), last_at=min(r["last_at"], until[r["student_id"]]))
        measured.setdefault(r["student_id"], []).append(r)
    cur.execute("""SELECT student_id, event_type, payload, created_at FROM events
                   WHERE student_id = ANY(%s) ORDER BY student_id, created_at""", (ids,))
    events = {}
    for r in cur.fetchall():
        sid = r["student_id"]
        if until is not None and r["created_at"] > until[sid]:
            continue
        first = measured.get(sid)
        # Only activity from before measuring began is estimated. The minute
        # of margin skips the page view logged just before its first report.
        if first and r["created_at"] >= first[0]["started_at"] - timedelta(minutes=1):
            continue
        # Seeded demo events are sample data, not something the visitor did.
        if safe_payload(r["payload"]).get("seeded"):
            continue
        events.setdefault(sid, []).append(r)
    return {sid: _summarize(_estimate_from_events(events.get(sid, []), idle_minutes)
                            + _measured_sessions(measured.get(sid, []), idle_minutes))
            for sid in set(events) | set(measured)}


def get_page_time_by_session(cur, student_id, idle_minutes=30.0):
    """Full Time-by-page detail for one student or demo visitor."""
    return page_time_for(cur, [student_id], idle_minutes).get(student_id) or _summarize([])


def get_page_time_breakdown(cur, student_id):
    """Per-page visits and time, used by the demo-session detail view."""
    return get_page_time_by_session(cur, student_id)["totals_by_page"]


def _all_page_time(cur, idle_minutes=30.0):
    """Time summaries for every real student, cached for the request."""
    cache = g if has_app_context() else None
    if cache is not None and getattr(cache, "_wink_page_time", None) is not None:
        return cache._wink_page_time
    cur.execute("SELECT id FROM students WHERE is_demo IS NOT TRUE AND is_admin IS NOT TRUE")
    result = page_time_for(cur, [r["id"] for r in cur.fetchall()], idle_minutes)
    if cache is not None:
        cache._wink_page_time = result
    return result


def get_page_time_summaries(cur, idle_minutes=30.0):
    """{student_id: {page_time_minutes, active_sessions, top_page}} for
    every real (non-demo) student."""
    out = {}
    for sid, d in _all_page_time(cur, idle_minutes).items():
        top = d["totals_by_page"][0] if d["totals_by_page"] and d["totals_by_page"][0]["minutes"] > 0 else None
        out[sid] = {
            "page_time_minutes": d["grand_total_minutes"],
            "active_sessions": d["session_count"],
            "top_page": top["label"] if top else "",
        }
    return out


def get_page_distribution(cur, idle_minutes=30.0):
    """Analytics > Distributions > Pages: for every student page, total
    time, visits, how many students used it, and average time per visit,
    across all real (non-demo) students. Same timing rules as the
    per-student Time by page view. Admin-only pages are left out."""
    agg = {}
    for sid, d in _all_page_time(cur, idle_minutes).items():
        for p in d["totals_by_page"]:
            if p["page"] in ("analytics", "admin_hub"):
                continue
            e = agg.setdefault(p["page"], {"page": p["page"], "label": p["label"], "visits": 0,
                                           "minutes": 0.0, "students": 0})
            e["visits"] += p["visits"]
            e["minutes"] += p["minutes"]
            e["students"] += 1
    out = sorted(agg.values(), key=lambda e: e["minutes"], reverse=True)
    total = sum(e["minutes"] for e in out) or 0
    for e in out:
        e["avg_minutes_per_visit"] = round(e["minutes"] / e["visits"], 1) if e["visits"] else 0
        e["share_pct"] = round(100 * e["minutes"] / total) if total else 0
        e["minutes"] = round(e["minutes"], 1)
    return out


def _demo_seconds(row, times):
    """Time actually spent in a demo. A demo whose account has since been
    removed keeps the figure recorded when it ended."""
    found = times.get(row["student_id"])
    return round(found["grand_total_minutes"] * 60) if found else row["duration_seconds"]


def _demo_questions(cur, student_ids):
    """{demo account id: questions the visitor really asked}."""
    cur.execute("""SELECT student_id, payload FROM events
                   WHERE student_id = ANY(%s) AND event_type='question_asked'""", (student_ids,))
    counts = {}
    for r in cur.fetchall():
        if not safe_payload(r["payload"]).get("seeded"):
            counts[r["student_id"]] = counts.get(r["student_id"], 0) + 1
    return counts


def get_demo_usage_stats(cur):
    cur.execute("""
        SELECT COUNT(*) as total_sessions,
               COALESCE(AVG(duration_seconds), 0) as avg_duration_seconds,
               COALESCE(MIN(duration_seconds), 0) as min_duration_seconds,
               COALESCE(MAX(duration_seconds), 0) as max_duration_seconds,
               COALESCE(SUM(questions_asked), 0) as total_questions_asked,
               COUNT(*) FILTER (WHERE ended_reason = 'expired') as expired_count
        FROM demo_sessions
    """)
    row = dict(cur.fetchone())
    # "Right now" means a page was in use in the last two minutes, so a demo
    # someone walked away from does not count.
    cur.execute("""SELECT COUNT(DISTINCT s.id) as n FROM students s JOIN active_time a ON a.student_id = s.id
                   WHERE s.is_demo=TRUE AND s.is_active=TRUE AND a.last_at > %s""",
                (utcnow_naive() - timedelta(minutes=2),))
    row["active_now"] = cur.fetchone()["n"] or 0
    cur.execute("SELECT student_id, duration_seconds, questions_asked, ended_reason FROM demo_sessions")
    stored = cur.fetchall()
    live = [r["student_id"] for r in stored if r["ended_reason"] == "active" and r["student_id"]]
    row["total_questions_asked"] += sum(_demo_questions(cur, live).values()) - sum(
        r["questions_asked"] for r in stored if r["ended_reason"] == "active")
    times = page_time_for(cur, [r["student_id"] for r in stored])
    lengths = [_demo_seconds(r, times) for r in stored]
    row["avg_duration_seconds"] = round(sum(lengths) / len(lengths)) if lengths else 0
    row["min_duration_seconds"] = min(lengths, default=0)
    row["max_duration_seconds"] = max(lengths, default=0)

    # Total uploads/tokens/cost across every demo account, mirroring what
    # the top-of-page stats row shows for real students (minus demo's).
    cur.execute("""SELECT COUNT(*) as n FROM events e JOIN students s ON s.id=e.student_id
                   WHERE e.event_type='file_uploaded' AND s.is_demo=TRUE""")
    row["total_uploads"] = cur.fetchone()["n"] or 0
    row["total_tokens"], row["total_estimated_cost_usd"] = _usage_total(
        cur, "JOIN students s ON s.id = t.student_id WHERE s.is_demo IS TRUE")
    return row


def get_demo_session_summaries(cur):
    """Per-session detail for the Demo Usage tab, matching the same depth
    get_student_summaries() gives real students -- uploads, tokens, and
    estimated cost, not just start time/duration/questions. Each demo_sessions
    row corresponds to exactly one student_id (start_demo() creates a
    fresh account per /demo/start), so unlike the Students table there's
    no separate "Sessions" count to show.
    """
    cur.execute("""
        SELECT id, student_id,
               to_char((started_at AT TIME ZONE 'UTC') AT TIME ZONE %s, 'Mon DD HH24:MI') as started,
               duration_seconds, questions_asked, ended_reason
        FROM demo_sessions
        ORDER BY started_at DESC
        LIMIT 100
    """, (viewer_zone(),))
    rows = [dict(r) for r in cur.fetchall()]
    if not rows:
        return rows
    sids = [r["student_id"] for r in rows if r["student_id"]]
    asked = _demo_questions(cur, sids)
    cur.execute("SELECT id, is_active FROM students WHERE id = ANY(%s)", (sids,))
    active_by_id = {r["id"]: r["is_active"] for r in cur.fetchall()}
    # Real uploads only -- _seed_demo never fabricates file_uploaded events
    # (only page_view/question_asked/practice_attempt/deadline_completed_
    # toggled), so this count needs no "seeded" filtering the way questions
    # and page visits do.
    cur.execute("""SELECT student_id, COUNT(*) as n FROM events
                   WHERE student_id = ANY(%s) AND event_type='file_uploaded'
                   GROUP BY student_id""", (sids,))
    uploads_by_id = {r["student_id"]: r["n"] for r in cur.fetchall()}
    token_usage = _get_token_usage_by_student(cur)
    times = page_time_for(cur, sids)
    for r in rows:
        sid = r["student_id"]
        r["duration_seconds"] = _demo_seconds(r, times)
        if sid in times or sid in asked:
            r["questions_asked"] = asked.get(sid, 0)
        r["visits"] = times[sid]["session_count"] if sid in times else 0
        r["uploads"] = uploads_by_id.get(sid, 0)
        r["is_active"] = bool(active_by_id.get(sid, False))
        usage = token_usage.get(sid, {"tokens": 0, "cost_usd": 0.0})
        r["total_tokens"] = usage["tokens"]
        r["estimated_cost_usd"] = usage["cost_usd"]
    return rows


def get_total_token_usage(cur):
    """AI cost of real students only."""
    tokens, cost = _usage_total(cur, "JOIN students s ON s.id = t.student_id "
                                     "WHERE s.is_demo IS NOT TRUE AND s.is_admin IS NOT TRUE")
    return {"total_tokens": tokens, "total_estimated_cost_usd": cost}


def get_admin_token_usage(cur):
    """AI cost of admin accounts' own use, shown on its own tile because
    admins are left out of every other statistic."""
    tokens, cost = _usage_total(cur, "JOIN students s ON s.id = t.student_id WHERE s.is_admin IS TRUE")
    return {"admin_tokens": tokens, "admin_estimated_cost_usd": cost}


def get_all_token_usage(cur):
    """Everyone together: students, admins, demos and school lookups."""
    return {"all_estimated_cost_usd": _usage_total(cur)[1]}


def get_student_summaries(cur):
    cur.execute("""
        WITH event_counts AS (
            SELECT student_id,
                   COUNT(*) FILTER (WHERE event_type IN ('login','account_created')) as sessions,
                   COUNT(*) FILTER (WHERE event_type='question_asked') as questions,
                   COUNT(*) FILTER (WHERE event_type='file_uploaded') as uploads
            FROM events GROUP BY student_id
        ),
        doc_counts AS (
            SELECT student_id, COUNT(*) as docs
            FROM documents WHERE student_id IS NOT NULL GROUP BY student_id
        )
        SELECT s.id, s.first_name, s.last_name, s.email, s.classification, s.major,
               COALESCE(NULLIF(s.university,''), 'Not set') as university,
               COALESCE(s.first_generation, FALSE) as first_generation,
               to_char((s.created_at AT TIME ZONE 'UTC') AT TIME ZONE %(zone)s, 'Mon DD YYYY') as joined,
               s.is_active, s.account_deleted_at, s.anonymized_at, s.email_verified,
               COALESCE(ec.sessions, 0) as sessions,
               COALESCE(ec.questions, 0) as questions,
               COALESCE(ec.uploads, 0) as uploads,
               COALESCE(dc.docs, 0) as docs
        FROM students s
        LEFT JOIN event_counts ec ON ec.student_id = s.id
        LEFT JOIN doc_counts dc ON dc.student_id = s.id
        WHERE s.is_demo IS NOT TRUE AND s.is_admin IS NOT TRUE
        ORDER BY s.created_at DESC
    """, {"zone": viewer_zone()})
    result = [dict(r) for r in cur.fetchall()]
    for r in result:
        r["account_deleted_at"] = r["account_deleted_at"].isoformat() if r["account_deleted_at"] else None
        r["anonymized_at"] = r["anonymized_at"].isoformat() if r["anonymized_at"] else None
    page_time = get_page_time_summaries(cur)
    token_usage = _get_token_usage_by_student(cur)
    for r in result:
        pt = page_time.get(r["id"], {})
        r["page_time_minutes"] = pt.get("page_time_minutes", 0)
        r["sessions"] = r["active_sessions"] = pt.get("active_sessions", 0)
        r["top_page"] = pt.get("top_page", "")
        usage = token_usage.get(r["id"], {"tokens": 0, "cost_usd": 0.0})
        r["total_tokens"] = usage["tokens"]
        r["estimated_cost_usd"] = usage["cost_usd"]
    return result


def compute_engagement_insights(cur):
    """Everything here is meant to describe real enrolled students, the
    same way get_student_summaries() and the Students tab do -- demo
    visitors have their own dedicated Demo Usage view (see
    get_demo_usage_stats/get_demo_session_summaries) with their own
    numbers, seeded backstory included. Before demo accounts stayed
    around indefinitely (see services/demo.py's end_demo_session), a
    demo row was usually gone again within hours, so most of the queries
    below could get away without an explicit is_demo filter -- deletion
    was quietly doing that job for them. Now that nothing is deleted,
    every one of them needs `s.is_demo IS NOT TRUE AND s.is_admin IS NOT TRUE` explicitly, or the
    growing pile of demo accounts (each carrying ~24 fake questions and
    ~48 fake page views from _seed_demo, on top of whatever the visitor
    actually did) silently swamps these "real student" numbers -- which
    is exactly what made By University show more students than are
    actually enrolled.
    """
    out = {}

    cur.execute("""
        SELECT COALESCE(NULLIF(s.university,''), 'Not set') as university,
               COUNT(DISTINCT s.id) as students,
               COUNT(*) FILTER (WHERE e.event_type IN ('login','account_created')) as sessions,
               COUNT(*) FILTER (WHERE e.event_type='question_asked') as questions,
               COUNT(*) FILTER (WHERE e.event_type='file_uploaded') as uploads
        FROM students s LEFT JOIN events e ON e.student_id = s.id
        WHERE s.is_demo IS NOT TRUE AND s.is_admin IS NOT TRUE
        GROUP BY 1 ORDER BY students DESC""")
    out["by_university"] = [dict(r) for r in cur.fetchall()]

    # A session is a visit to WINK, ended by 30 minutes away: the same
    # measure as the Time Spent column.
    cur.execute("""SELECT id, COALESCE(NULLIF(university,''),'Not set') as university FROM students
                   WHERE is_demo IS NOT TRUE AND is_admin IS NOT TRUE""")
    school_of = {r["id"]: r["university"] for r in cur.fetchall()}
    totals = {}
    for sid, d in _all_page_time(cur).items():
        for key in (None, school_of.get(sid)):
            v = totals.setdefault(key, [0, 0.0])
            v[0] += d["session_count"]
            v[1] += d["grand_total_minutes"]
    average = lambda v: round(v[1] / v[0], 1) if v[0] else 0
    out["total_sessions"] = totals.get(None, [0])[0]
    out["avg_session_minutes"] = average(totals.get(None, [0, 0]))
    out["avg_session_minutes_by_university"] = {u: average(v) for u, v in totals.items() if u is not None}
    for row in out["by_university"]:
        row["sessions"] = totals.get(row["university"], [0])[0]

    # Of students who joined at least a week ago and have used WINK, the
    # share who used it in two or more different weeks.
    cur.execute(f"""
        SELECT e.student_id, COUNT(DISTINCT date_trunc('week', {LOCAL_EVENT})) as weeks
        FROM events e JOIN students s ON s.id = e.student_id
        WHERE s.is_demo IS NOT TRUE AND s.is_admin IS NOT TRUE
          AND s.created_at <= NOW() - INTERVAL '7 days'
        GROUP BY e.student_id""", (config.APP_TIMEZONE,))
    week_rows = cur.fetchall()
    total_active = len(week_rows)
    returning = sum(1 for r in week_rows if r["weeks"] >= 2)
    out["retention_pct"] = round(returning / total_active * 100, 1) if total_active else 0

    # Time actually spent in WINK before the first question. Days away from
    # WINK after signing up are not counted.
    cur.execute("""
        SELECT s.id, MIN(e.created_at) as first_q
        FROM students s JOIN events e ON e.student_id = s.id AND e.event_type = 'question_asked'
        WHERE s.is_demo IS NOT TRUE AND s.is_admin IS NOT TRUE
        GROUP BY s.id""")
    first_q = {r["id"]: r["first_q"] for r in cur.fetchall()}
    before = page_time_for(cur, list(first_q), until=first_q)
    # Students with no timing recorded before that question are left out.
    gaps = [d["grand_total_minutes"] for d in before.values() if d["grand_total_minutes"] > 0]
    # The middle value, so one student who first asks weeks later does not
    # distort it.
    out["avg_minutes_to_first_question"] = round(median(gaps), 1) if gaps else None

    cur.execute("""
        SELECT EXTRACT(DOW FROM l.at)::int as dow, EXTRACT(HOUR FROM l.at)::int as hour, COUNT(*) as n
        FROM (SELECT (e.created_at AT TIME ZONE 'UTC') AT TIME ZONE %s as at
              FROM events e JOIN students s ON s.id = e.student_id
              WHERE e.event_type='question_asked' AND s.is_demo IS NOT TRUE AND s.is_admin IS NOT TRUE) l
        GROUP BY 1,2""", (viewer_zone(),))
    grid = [[0]*24 for _ in range(7)]
    for r in cur.fetchall():
        grid[r["dow"]][r["hour"]] = r["n"]
    out["usage_heatmap"] = grid

    cur.execute("""
        SELECT d.due_date, COUNT(*) as n FROM deadlines d JOIN students s ON s.id = d.student_id
        WHERE d.due_date IS NOT NULL AND d.status IS DISTINCT FROM 'superseded' AND s.is_demo IS NOT TRUE AND s.is_admin IS NOT TRUE GROUP BY d.due_date""")
    due_by_date = {r["due_date"]: r["n"] for r in cur.fetchall()}
    cur.execute(f"""
        SELECT ({LOCAL_EVENT})::date as d, COUNT(*) as n FROM events e JOIN students s ON s.id = e.student_id
        WHERE e.event_type='question_asked' AND s.is_demo IS NOT TRUE AND s.is_admin IS NOT TRUE GROUP BY 1""",
        (config.APP_TIMEZONE,))
    q_by_date = {r["d"]: r["n"] for r in cur.fetchall()}
    spikes = []
    for due_date, n_due in due_by_date.items():
        same_day = q_by_date.get(due_date, 0)
        prior_3 = sum(q_by_date.get(due_date - timedelta(days=k), 0) for k in range(1, 4))
        spikes.append({
            "due_date": due_date.isoformat(), "deadlines_due": n_due,
            "questions_same_day": same_day, "questions_prior_3_days": prior_3
        })
    spikes.sort(key=lambda x: x["due_date"])
    out["deadline_spikes"] = spikes[-30:]  

    cur.execute("""
        SELECT e.event_type, COUNT(*) as n FROM events e JOIN students s ON s.id = e.student_id
        WHERE e.event_type IN ('file_uploaded','temp_file_used','global_file_uploaded')
          AND s.is_demo IS NOT TRUE AND s.is_admin IS NOT TRUE
        GROUP BY e.event_type""")
    mix = {r["event_type"]: r["n"] for r in cur.fetchall()}
    out["upload_mix"] = {
        "permanent": mix.get("file_uploaded", 0),
        "temporary": mix.get("temp_file_used", 0),
        "global": mix.get("global_file_uploaded", 0),
    }

    cur.execute("""
        SELECT id, orig_name, university, course as label,
               to_char((uploaded_at AT TIME ZONE 'UTC') AT TIME ZONE %s,'Mon DD YYYY') as uploaded_at
        FROM documents
        WHERE student_id IS NULL AND uploaded_at < NOW() - INTERVAL '90 days'
        ORDER BY documents.uploaded_at ASC LIMIT 20""", (viewer_zone(),))
    out["stale_global_docs"] = [dict(r) for r in cur.fetchall()]

    cur.execute("""
        SELECT
          COUNT(*) FILTER (
            WHERE EXISTS (
              SELECT 1 FROM documents gd
              WHERE gd.student_id IS NULL
                AND lower(gd.university) IN (lower(st.university), 'all')
                AND gd.uploaded_at <= e.created_at
            )
          ) as with_docs,
          COUNT(*) as total
        FROM events e JOIN students st ON st.id = e.student_id
        WHERE e.event_type = 'question_asked' AND st.is_demo IS NOT TRUE AND st.is_admin IS NOT TRUE""")
    row = cur.fetchone()
    out["general_doc_availability_pct"] = (
        round(row["with_docs"] / row["total"] * 100, 1) if row and row["total"] else 0
    )

    cur.execute("""
        SELECT (e.payload::json->>'q') as question, COUNT(*) as n, COUNT(DISTINCT e.student_id) as n_students
        FROM events e JOIN students s ON s.id = e.student_id
        WHERE e.event_type = 'question_asked'
          AND s.is_demo IS NOT TRUE AND s.is_admin IS NOT TRUE
          AND e.created_at >= NOW() - INTERVAL '7 days'
          AND length(e.payload::json->>'q') > 8
        GROUP BY (e.payload::json->>'q')
        HAVING COUNT(DISTINCT e.student_id) >= 2
        ORDER BY n_students DESC, n DESC
        LIMIT 15
    """)
    out["common_questions"] = [dict(r) for r in cur.fetchall()]

    return out


def _delete_student_content(cur, student_id):
    """Removes what the student typed or uploaded. What is left is counts and
    timings (events without their details, token usage, time on pages)."""
    for table in ("document_chunks", "deadlines", "answer_logs", "conversations", "documents",
                  "practice_questions", "grading_weights", "course_colors", "password_resets",
                  "lti_links", "past_documents", "semester_history"):
        cur.execute(f"DELETE FROM {table} WHERE student_id=%s", (student_id,))
    cur.execute("UPDATE events SET payload='{}' WHERE student_id=%s", (student_id,))


def remove_student_files(student_id):
    """Call only after the database deletion has been committed."""
    folder = os.path.join(config.UPLOAD_FOLDER, str(int(student_id)))
    try:
        if os.path.isdir(folder):
            shutil.rmtree(folder)
    except OSError as e:
        log_error("services.analytics.remove_student_files", e)


def _anonymize_student_sql(cur, student_id):
    """The actual SQL work of anonymize_student_record() below, using a
    cursor the caller already has open — no connection handling, no
    commit. Exists so a caller that needs anonymization to happen
    atomically alongside something else in the same transaction (see
    auth.py's delete_account(), which must not commit "account deleted"
    without anonymization actually having happened too) can do so,
    without duplicating this SQL.

    Returns the new opaque label on success, or None if the student
    wasn't found or was already anonymized — same contract as the
    public function below."""
    cur.execute("SELECT id, email, anonymized_at FROM students WHERE id=%s", (student_id,))
    target = cur.fetchone()
    if not target or target["anonymized_at"]:
        return None
    original_email = target["email"]
    code = secrets.token_hex(6)
    cur.execute("""UPDATE students SET first_name=%s, last_name=%s, email=%s,
                   password_hash=%s, anonymized_at=NOW() WHERE id=%s""",
                ("Anonymized", f"Student-{code}", f"anon-{code}@anonymized.wink",
                 generate_password_hash(secrets.token_hex(32)), student_id))
    _delete_student_content(cur, student_id)
    cur.execute("""UPDATE students SET university_other_name=NULL, mfa_secret=NULL, mfa_enabled=FALSE
                   WHERE id=%s""", (student_id,))
    # email_events (SES bounce/complaint log) has no foreign key to the
    # students table — it's keyed by email address alone — so it has to be
    # scrubbed by matching the original address directly, using the value
    # captured above before it was overwritten.
    if original_email:
        cur.execute("DELETE FROM waitlist WHERE lower(email)=lower(%s)", (original_email,))
        cur.execute("""UPDATE email_events SET email=%s, detail=NULL WHERE lower(email)=lower(%s)""",
                    (f"anon-{code}@anonymized.wink", original_email))
        cur.execute("""UPDATE email_suppressions SET email=%s WHERE lower(email)=lower(%s)""",
                    (f"anon-{code}@anonymized.wink", original_email))
    return f"Student-{code}"


def anonymize_student_record(student_id):
    """Shared by both the admin-triggered anonymization action and a
    student's own account deletion — replaces identifying fields with an
    opaque, untraceable label and scrubs the student's original email
    address from every place WINK logs it independently of the students
    row itself.

    Irreversible. The name and email are overwritten, and the student's
    documents, chats, questions, deadlines, practice and grade entries are
    deleted, along with their uploaded files. Only activity counts and timings
    remain. It cannot reach database backups or archive files downloaded
    earlier.

    This function manages its own connection/commit — fine for the
    admin-triggered action, which has nothing else that needs to succeed
    or fail together with it. If you need anonymization to happen
    atomically alongside something else (see delete_account() in
    auth.py), use _anonymize_student_sql() directly on your own cursor
    instead of this wrapper.

    Returns the new opaque label (e.g. "Student-a1b2c3") on success,
    or None if the student wasn't found or was already anonymized.
    """
    if not config.DB_URL:
        return None
    with db_cursor(commit=True) as cur:
        label = _anonymize_student_sql(cur, student_id)
    if label:
        remove_student_files(student_id)
    return label
