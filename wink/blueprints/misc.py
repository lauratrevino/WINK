import json
import time
from urllib.parse import quote, unquote
from datetime import datetime, timezone

from flask import Blueprint, Response, g, jsonify, render_template, request, send_file, session

from .. import config
from ..errors import log_error
from ..extensions import csrf, db_cursor, generate_csrf_token
from ..security import admin_page_required, login_required, page_login_required, rate_limited
from ..services.activity import record, to_local, viewer_zone
from ..services.analytics import log_event
from ..services.campus_resources import refresh_all_known_resources
from ..services.cron import cron_job
from ..services.email import send_email
from ..services.health import run_health_checks, overall_status
from ..services.school_art import ART, art_path, recolored
from ..services.school_profile import ensure_profile, get_profile, readable, school_name, theme_css

from ..services.email_prefs import set_choices, student_from_token

bp = Blueprint("misc", __name__)

_APP_START_TIME = time.time()


PRIVACY_EFFECTIVE_DATE = "Sunday, December 27th, 2026"
TERMS_EFFECTIVE_DATE = "Sunday, December 27th, 2026"


SCHOOL_COOKIE = "wink_school"
# Signed-out pages that also take on the school's colors.
PUBLIC_THEMED = {"misc.landing", "auth.register", "auth.login"}


def _listed(name):
    """A school from the registration list, or '' (never free text)."""
    name = (name or "").strip()
    return name if name in config.UNIVERSITIES and name != "Other" else ""


def current_school():
    """?school= link first, then the signed-in student, then the last school
    used on this device."""
    name = _listed(request.args.get("school"))
    if name:
        return name
    if session.get("sid") and config.DB_URL:
        with db_cursor() as cur:
            cur.execute("SELECT university, university_other_name FROM students WHERE id=%s", (session["sid"],))
            row = cur.fetchone()
        if row:
            return school_name(row)
    return unquote(request.cookies.get(SCHOOL_COOKIE, ""))[:200]


@bp.route("/theme.css")
def school_theme():
    """Colors and map location for the current school."""
    css, name = ":root{}\n", ""
    try:
        name = current_school()
        # Only signed-in students or listed schools can start a paid lookup.
        if session.get("sid"):
            ensure_profile(name)
        css = theme_css(name, get_profile(name))
    except Exception as e:
        log_error("misc.school_theme", e)
    response = Response(css, mimetype="text/css", headers={"Cache-Control": "private, no-store"})
    if session.get("sid") and name and not session.get("is_demo"):
        # Lets the sign-in page on this device keep the school's look.
        response.set_cookie(SCHOOL_COOKIE, quote(name), max_age=31536000, samesite="Lax",
                            secure=request.is_secure, httponly=True)
    return response


@bp.route("/school-theme")
def school_theme_preview():
    """Used by the registration page as soon as a school is picked."""
    name = _listed(request.args.get("school"))
    if not name:
        return jsonify(ready=False, css="")
    profile = get_profile(name)
    if not profile and not rate_limited(f"school-look:{request.remote_addr}", max_calls=30, window_seconds=3600):
        ensure_profile(name)
    return jsonify(ready=bool(profile), css=theme_css(name, profile) if profile else "")


@bp.route("/art/<name>")
def school_art(name):
    """The WINK character, dressed in the current school's colors."""
    if name not in ART:
        return "", 404
    try:
        school = current_school()
        profile = get_profile(school)
        if profile:
            data, mimetype = recolored(name, readable(profile["primary_color"], 4.5),
                                       readable(profile["accent_color"] or "#FF8200", 2.4))
            response = Response(data, mimetype=mimetype)
            response.add_etag()
            response.headers["Cache-Control"] = "private, no-cache"
            return response.make_conditional(request)
    except Exception as e:
        log_error("misc.school_art", e)
    response = send_file(art_path(name))
    response.headers["Cache-Control"] = "private, no-cache"
    return response


@bp.after_app_request
def add_school_theme(response):
    """Links the school theme into signed-in pages, sign-in and registration."""
    if ((g.get("student") or request.endpoint in PUBLIC_THEMED) and response.mimetype == "text/html"
            and request.method == "GET" and not response.direct_passthrough and not response.is_streamed):
        href = "/theme.css"
        school = _listed(request.args.get("school"))
        if school:
            href += "?school=" + quote(school)
            response.set_cookie(SCHOOL_COOKIE, quote(school), max_age=31536000, samesite="Lax",
                                secure=request.is_secure, httponly=True)
        body = response.get_data(as_text=True)
        response.set_data(body.replace("</head>", f'<link rel="stylesheet" href="{href}">\n</head>', 1))
    return response


@bp.route("/")
def landing():
    try:
        return render_template(
            "landing.html",
            admin_email=config.ADMIN_EMAIL,
            privacy_updated_date=PRIVACY_EFFECTIVE_DATE,
            terms_updated_date=TERMS_EFFECTIVE_DATE,
        )
    except Exception as e:
        log_error("misc.landing", e)
        return render_template(
            "landing.html",
            admin_email=config.ADMIN_EMAIL,
            privacy_updated_date=PRIVACY_EFFECTIVE_DATE,
            terms_updated_date=TERMS_EFFECTIVE_DATE,
        )


@bp.route("/email-off/<token>", methods=["GET", "POST"])
@csrf.exempt  # the signed link is the proof; no sign-in needed to stop emails
def email_off(token):
    student_id = student_from_token(token)
    done = False
    if student_id and request.method == "POST":
        set_choices(student_id, False, False)
        done = True
    return render_template("email_off.html", valid=bool(student_id), done=done), (200 if student_id else 404)


@bp.route("/privacy")
def privacy():
    # Intentionally public (no login_required) — AWS SES reviewers and
    # prospective users need to read this without an account.
    try:
        return render_template(
            "privacy.html",
            admin_email=config.ADMIN_EMAIL,
            updated_date=PRIVACY_EFFECTIVE_DATE,
        )
    except Exception as e:
        log_error("misc.privacy", e)
        return render_template("privacy.html", admin_email=config.ADMIN_EMAIL, updated_date=PRIVACY_EFFECTIVE_DATE)


@bp.route("/terms")
def terms():
    # Intentionally public (no login_required) — same reasoning as /privacy
    # above: this needs to be readable without an account, and it's the
    # single canonical version linked from the landing page footer. The
    # checkbox students use to agree at
    # registration live separately in register.html, but should never
    # contain terms that contradict what's published here.
    try:
        return render_template("terms.html", updated_date=TERMS_EFFECTIVE_DATE)
    except Exception as e:
        log_error("misc.terms", e)
        return render_template("terms.html", updated_date=TERMS_EFFECTIVE_DATE)


@bp.route("/manual")
@page_login_required
def manual():
    try:
        s = g.student
        log_event(s["id"], "page_view", {"page": "manual"})
        return render_template("manual.html", s=s, admin_email=config.ADMIN_EMAIL, active="manual")
    except Exception as e:
        log_error("misc.manual", e)
        return f"<h2>Something went wrong</h2><p>Please try again, or <form method='POST' action='/logout' style='display:inline'><input type='hidden' name='csrf_token' value='{generate_csrf_token()}'><button type='submit' style='background:none;border:none;padding:0;color:#0645AD;text-decoration:underline;cursor:pointer;font:inherit;'>log out</button></form> and back in.</p>", 500


@bp.route("/report-problem", methods=["POST"])
@login_required
def report_problem():
    s = g.student
    data = request.get_json(silent=True) or {}
    message = str(data.get("message") or "").strip()[:4000]
    if not message:
        return jsonify({"error": "Please describe the problem."}), 400
    if rate_limited(f"report:{s['id']}", max_calls=10, window_seconds=3600):
        return jsonify({"error": "Too many reports. Please try again later."}), 429
    page = str(data.get("page") or "")[:200]
    context = str(data.get("context") or "")[:400]
    try:
        # Saved first, so a report is kept even if the email does not go out.
        with db_cursor(commit=True) as cur:
            cur.execute("INSERT INTO events(student_id, event_type, payload) VALUES(%s, 'problem_report', %s)",
                        (s["id"], json.dumps({"message": message, "page": page, "context": context})))
    except Exception as e:
        log_error("misc.report_problem", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500
    send_email(config.SUPPORT_EMAIL, "WINK problem report",
               f"Student #{s['id']}\nPage: {page}\n{context}\n\n{message}")
    return jsonify({"success": True})


ACTIVITY_PAGES = {
    "/dashboard": "dashboard", "/documents": "documents", "/documents-page": "documents",
    "/calendar-page": "calendar", "/chat-page": "chat", "/practice-page": "practice",
    "/grades-page": "grades", "/progress-page": "progress", "/wrapped-page": "wrapped",
    "/manual": "manual", "/analytics-page": "analytics", "/admin-page": "admin_hub",
}


@bp.route("/activity", methods=["POST"])
@login_required
def activity():
    """Time-on-screen reports from static/js/activity.js."""
    data = request.get_json(silent=True) or {}
    page = ACTIVITY_PAGES.get(str(data.get("path", "")))
    visit = str(data.get("visit", ""))[:32]
    seconds = data.get("seconds")
    if page and visit and isinstance(seconds, int):
        with db_cursor(commit=True) as cur:
            record(cur, g.student["id"], visit, page, seconds)
    return "", 204


@bp.route("/problem-reports")
@admin_page_required
def problem_reports():
    with db_cursor() as cur:
        cur.execute("""SELECT e.payload, to_char((e.created_at AT TIME ZONE 'UTC') AT TIME ZONE %s,'Mon DD YYYY HH24:MI') AS ts, s.email
                       FROM events e LEFT JOIN students s ON s.id = e.student_id
                       WHERE e.event_type = 'problem_report' ORDER BY e.id DESC LIMIT 200""", (viewer_zone(),))
        rows = [dict(r) for r in cur.fetchall()]
    for r in rows:
        if isinstance(r["payload"], str):
            r["payload"] = json.loads(r["payload"])
    return render_template("problem_reports.html", reports=rows)


@bp.route("/health")
def health():
    """Deliberately minimal and unauthenticated — this is the endpoint
    uptime monitors and load balancers hit, so it must stay reachable
    without a session. It returns only pass/fail, never configuration
    detail; the full diagnostic breakdown lives at /health-page, which
    requires an admin login."""
    checks = run_health_checks()
    overall = overall_status(checks)
    return jsonify({
        "status": "ok" if overall != "fail" else "degraded",
    }), (200 if overall != "fail" else 503)


@bp.route("/health-page")
@admin_page_required
def health_page():
    checks = run_health_checks()
    overall = overall_status(checks)
    ok_count = sum(1 for status, _ in checks.values() if status == "ok")
    warn_count = sum(1 for status, _ in checks.values() if status == "warn")
    fail_count = sum(1 for status, _ in checks.values() if status == "fail")
    uptime_seconds = round(time.time() - _APP_START_TIME)
    try:
        return render_template(
            "health.html",
            overall_status=overall,
            checks=checks,
            ok_count=ok_count,
            warn_count=warn_count,
            fail_count=fail_count,
            uptime_seconds=uptime_seconds,
            checked_at=to_local(datetime.now(timezone.utc).replace(tzinfo=None)).strftime("%b %d, %Y %I:%M %p %Z"),
        )
    except Exception as e:
        log_error("misc.health_page", e)
        return jsonify({"status": overall}), (200 if overall != "fail" else 503)


@bp.route("/refresh-campus-resources", methods=["POST"])
@csrf.exempt
@cron_job("refresh_campus_resources")
def refresh_campus_resources(run_id):
    """Refreshes the cached campus-resource contact info (Financial Aid,
    Counseling, Advising, etc. — see services/campus_resources.py) for
    every university with at least one active student, so the chat
    system prompt can serve these from cache instead of running a live
    web_search on every message that touches one of these offices. Meant
    to be called periodically (e.g. weekly) by an external scheduler,
    same pattern as /send-deadline-reminders and /send-weekly-digest."""
    with db_cursor() as cur:
        cur.execute("""SELECT DISTINCT university FROM students
                       WHERE is_active IS TRUE AND account_deleted_at IS NULL
                       AND university IS NOT NULL AND university <> '' AND university <> 'Other'""")
        universities = [r["university"] for r in cur.fetchall()]

    processed = 0
    failed = 0
    for university in universities:
        results = refresh_all_known_resources(university)
        processed += 1
        failed += sum(1 for ok in results.values() if not ok)

    return {"number_processed": processed, "number_failed": failed, "universities": universities}


# Blackboard sign-in routes, on this blueprint. Imported last to avoid a cycle.
from . import lti  # noqa: E402,F401
