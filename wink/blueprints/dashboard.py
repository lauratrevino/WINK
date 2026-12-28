
from flask import Blueprint, g, jsonify, render_template, request, session

from .. import config
from ..errors import log_error
from ..services.school_profile import ensure_profile, get_help, school_name
from ..extensions import generate_csrf_token, db_cursor
from ..security import login_required, page_login_required
from ..services.analytics import log_event, get_questions_this_month
from ..services.course_colors import ensure_course_colors
from ..services.deadlines import get_upcoming_deadlines
from ..services.documents import get_docs
from ..services.motivation import get_motivation
from ..services.progress import get_student_progress
from ..services.email_prefs import set_choices
from ..universities_list import UNIVERSITIES
from ..services.demo import doc_limit


bp = Blueprint("dashboard", __name__)


@bp.route("/dashboard")
@page_login_required
def dashboard():
    try:
        s = g.student
        docs = get_docs(s["id"])
        course_names = sorted({(d.get("course") or "").strip() for d in docs
                                if (d.get("course") or "").strip()}, key=str.lower)
        course_colors = ensure_course_colors(s["id"], course_names)
        upcoming_deadlines = get_upcoming_deadlines(s["id"], days_ahead=7)
        questions_this_month = get_questions_this_month(s["id"])
        progress = get_student_progress(s["id"])
        # Avoid showing the same motivational quote twice in a row for this
        # student — tracked in their session (already used for login state),
        # not the database, since this is a cosmetic nicety, not data worth
        # persisting long-term.
        encouragement = get_motivation(exclude_text=session.get("last_motivation"))
        session["last_motivation"] = encouragement["text"]
        log_event(s["id"], "page_view", {"page": "dashboard"})
        school = school_name(s)
        ensure_profile(school)
        return render_template("dashboard.html", s=s, admin_email=config.ADMIN_EMAIL, docs=docs,
                               active="dashboard", max_docs=doc_limit(s, docs),
                               upcoming_deadlines=upcoming_deadlines,
                               questions_this_month=questions_this_month,
                               classifications=config.CLASSIFICATIONS, majors=config.MAJORS,
                               universities=UNIVERSITIES,
                               course_colors=course_colors, progress=progress,
                               encouragement=encouragement, campus_help=get_help(school))
    except Exception as e:
        log_error("dashboard.dashboard", e)
        return f"<h2>Something went wrong</h2><p>Please try again, or <form method='POST' action='/logout' style='display:inline'><input type='hidden' name='csrf_token' value='{generate_csrf_token()}'><button type='submit' style='background:none;border:none;padding:0;color:#0645AD;text-decoration:underline;cursor:pointer;font:inherit;'>log out</button></form> and back in.</p>", 500


@bp.route("/update-profile", methods=["POST"])
@login_required
def update_profile():
    try:
        s = g.student
        data = request.get_json() or {}
        first_name = (data.get("first_name") or "").strip()[:100]
        last_name = (data.get("last_name") or "").strip()[:100]
        classification = (data.get("classification") or "").strip()
        major = (data.get("major") or "").strip()
        university = (data.get("university") or "").strip()[:200]
        # Only meaningful (and only stored) when university == "Other" —
        # same free-text field captured at registration; see auth.py's
        # register() for why this exists.
        other_university_name = (data.get("other_university_name") or "").strip()[:200] or None
        preferred_language = data.get("preferred_language")
        if not all([first_name, last_name, classification, major, university]):
            return jsonify({"error": "All fields are required."}), 400
        if classification not in config.CLASSIFICATIONS or major not in config.MAJORS:
            return jsonify({"error": "Please choose a valid classification and major."}), 400
        if university not in config.UNIVERSITIES:
            return jsonify({"error": "Please choose your university from the list."}), 400
        if university == "Other" and not other_university_name:
            return jsonify({"error": "Please tell us what school or organization you're with."}), 400
        if university != "Other":
            other_university_name = None  # only meaningful for "Other" — ignore if sent otherwise
        if preferred_language is not None and preferred_language and preferred_language not in config.PREFERRED_LANGUAGES:
            return jsonify({"error": "Please choose a supported language."}), 400
        if not config.DB_URL:
            return jsonify({"error": "No database configured."}), 500
        with db_cursor(commit=True) as cur:
            cur.execute("SELECT university FROM students WHERE id=%s", (s["id"],))
            old_university = (cur.fetchone() or {}).get("university") or ""
            if preferred_language is not None:
                cur.execute("""UPDATE students SET first_name=%s, last_name=%s,
                               classification=%s, major=%s, university=%s, university_other_name=%s, preferred_language=%s
                               WHERE id=%s""",
                            (first_name, last_name, classification, major, university, other_university_name, preferred_language, s["id"]))
            else:
                cur.execute("""UPDATE students SET first_name=%s, last_name=%s,
                               classification=%s, major=%s, university=%s, university_other_name=%s WHERE id=%s""",
                            (first_name, last_name, classification, major, university, other_university_name, s["id"]))
            if old_university.strip().lower() != university.strip().lower():
                # Remove deadlines that came from the OLD university's global
                # reference documents — they no longer apply now that the
                # student is somewhere else. Deadlines from the student's own
                # uploaded documents, and from any 'ALL universities' global
                # document, are untouched (a global doc's student_id is NULL,
                # so this can never match a personal upload).
                cur.execute("""DELETE FROM deadlines WHERE student_id=%s AND completed IS NOT TRUE AND document_id IN (
                               SELECT id FROM documents WHERE student_id IS NULL
                               AND lower(university) != lower(%s) AND lower(university) != 'all')""",
                            (s["id"], university))
        log_event(s["id"], "profile_updated", {"classification": classification, "major": major, "university": university})
        profile = {"first_name": first_name, "last_name": last_name,
                   "classification": classification, "major": major,
                   "university": university}
        if preferred_language is not None:
            profile["preferred_language"] = preferred_language
        return jsonify({"success": True, "profile": profile})
    except Exception as e:
        log_error("dashboard.update_profile", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/email-preferences", methods=["POST"])
@login_required
def email_preferences():
    data = request.get_json(silent=True) or {}
    try:
        set_choices(g.student["id"], data.get("reminders") is True, data.get("digest") is True)
        return jsonify({"success": True})
    except Exception as e:
        log_error("dashboard.email_preferences", e)
        return jsonify({"error": "That didn't save. Please try again."}), 500
