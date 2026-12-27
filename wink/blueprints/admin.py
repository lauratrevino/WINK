
from flask import Blueprint, g, jsonify, render_template, request, redirect

from .. import config
from ..errors import log_error
from ..extensions import generate_csrf_token, db_cursor
from ..security import admin_page_required, admin_required
from ..services.activity import viewer_zone
from ..services.analytics import (anonymize_student_record, compute_engagement_insights,
                                   get_demo_session_summaries, get_demo_usage_stats, get_page_time_breakdown,
                                   get_page_time_by_session, get_page_distribution,
                                   get_student_summaries, get_total_token_usage, get_admin_token_usage, get_all_token_usage, log_event, safe_payload)
from ..services.demo import purge_demo_data_before_today
from ..services.insights import get_deadline_followthrough, get_export_rows, get_insights_extra
from ..services.health import run_health_checks, overall_status
from ..universities_list import UNIVERSITIES
from ..services.school_profile import remove_crisis_number, set_map, schools_in_use

bp = Blueprint("admin", __name__)


@bp.route("/analytics-page")
@admin_page_required
def analytics_page():
    try:
        s = g.student
        log_event(s["id"], "page_view", {"page": "analytics"})
        return render_template("analytics.html", s=s, active="analytics", universities=UNIVERSITIES)
    except Exception as e:
        log_error("admin.analytics_page", e)
        return f"<h2>Something went wrong</h2><p>Please try again, or <form method='POST' action='/logout' style='display:inline'><input type='hidden' name='csrf_token' value='{generate_csrf_token()}'><button type='submit' style='background:none;border:none;padding:0;color:#0645AD;text-decoration:underline;cursor:pointer;font:inherit;'>log out</button></form> and back in.</p>", 500


@bp.route("/analytics-data")
@admin_required
def analytics_data():
    try:
        if not config.DB_URL: return jsonify({"error": "No database"}), 500
        with db_cursor() as cur:
            cur.execute("SELECT COUNT(*) as n FROM students WHERE is_demo IS NOT TRUE AND is_admin IS NOT TRUE")
            total_s = cur.fetchone()["n"]

            # These three are scoped to
            # real students (JOIN + is_demo filter) for the same reason as
            # compute_engagement_insights in services/analytics.py: demo
            # accounts are never deleted now, so an unfiltered COUNT(*)
            # here would keep growing to include every demo session's
            # seeded fake activity. Demo has its own numbers on the Demo
            # Usage tab.
            cur.execute("""SELECT COUNT(*) as n FROM events e JOIN students s ON s.id=e.student_id
                           WHERE e.event_type='question_asked' AND s.is_demo IS NOT TRUE AND s.is_admin IS NOT TRUE""")
            total_q = cur.fetchone()["n"]

            cur.execute("""SELECT COUNT(*) as n FROM events e JOIN students s ON s.id=e.student_id
                           WHERE e.event_type='file_uploaded' AND s.is_demo IS NOT TRUE AND s.is_admin IS NOT TRUE""")
            total_up = cur.fetchone()["n"]

            students = get_student_summaries(cur)
            _follow = get_deadline_followthrough(cur)
            for _s in students:
                _f = _follow.get(_s["id"], {})
                _s["deadlines_past_due"] = _f.get("past_due", 0)
                _s["deadlines_completed"] = _f.get("completed", 0)
                _s["deadlines_on_time"] = _f.get("on_time", 0)


            cur.execute("SELECT major, COUNT(*) as n FROM students WHERE is_demo IS NOT TRUE AND is_admin IS NOT TRUE GROUP BY major ORDER BY n DESC")
            by_major = [dict(r) for r in cur.fetchall()]
            page_distribution = get_page_distribution(cur)

            cur.execute("SELECT classification, COUNT(*) as n FROM students WHERE is_demo IS NOT TRUE AND is_admin IS NOT TRUE GROUP BY classification ORDER BY n DESC")
            by_class = [dict(r) for r in cur.fetchall()]

            token_totals = get_total_token_usage(cur)

        return jsonify({
            "total_students": total_s,
            "total_sessions": sum(s["sessions"] for s in students),
            "total_questions": total_q,
            "total_uploads": total_up,
            "students": students,
            "by_major": by_major,
            "page_distribution": page_distribution,
            "by_class": by_class,
            **token_totals,
        })
    except Exception as e:
        log_error("admin.analytics_data", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/analytics-data-full")
@admin_required
def analytics_data_full():
    try:
        if not config.DB_URL: return jsonify({"error": "No database"}), 500
        with db_cursor() as cur:
            cur.execute("SELECT COUNT(*) as n FROM students WHERE is_demo IS NOT TRUE AND is_admin IS NOT TRUE"); total_s = cur.fetchone()["n"]
            # See compute_engagement_insights()'s docstring in
            # services/analytics.py: these all need an explicit is_demo
            # exclusion now that demo accounts (and their seeded fake
            # activity) stick around indefinitely instead of getting
            # deleted at the end of each session. Demo has its own tab
            # with its own real numbers.
            cur.execute("""SELECT COUNT(*) as n FROM events e JOIN students s ON s.id=e.student_id
                           WHERE e.event_type='question_asked' AND s.is_demo IS NOT TRUE AND s.is_admin IS NOT TRUE""")
            total_q = cur.fetchone()["n"]
            cur.execute("""SELECT COUNT(*) as n FROM events e JOIN students s ON s.id=e.student_id
                           WHERE e.event_type='file_uploaded' AND s.is_demo IS NOT TRUE AND s.is_admin IS NOT TRUE""")
            total_up = cur.fetchone()["n"]

            students = get_student_summaries(cur)
            _follow = get_deadline_followthrough(cur)
            for _s in students:
                _f = _follow.get(_s["id"], {})
                _s["deadlines_past_due"] = _f.get("past_due", 0)
                _s["deadlines_completed"] = _f.get("completed", 0)
                _s["deadlines_on_time"] = _f.get("on_time", 0)

            # Reads from answer_logs rather than pairing up question_asked/
            # answer_given events — same reasoning as student_conversations()
            # above: answer_logs has the full question+answer together on one
            # row, and it's the only place that still holds the full answer
            # text. (A separate short-snippet "questions" feed used to be
            # built here too, straight from the question_asked events'
            # 200-char payload — but nothing in the frontend ever rendered
            # it once this conversations feed and the Insights tab's
            # "common questions" existed, so it was a dead query on every
            # page load and has been removed.)
            # Ordered by recency (most recent exchange first), not by
            # student id: this feed is capped at 200 rows, and sorting by
            # s.id first meant the lowest-id (oldest-registered) students'
            # entire histories filled that cap before any newer activity
            # -- a fresh demo session or a new student's first chat --
            # ever got a chance to appear. That's what made the demo look
            # like it had "stopped recording": the exchanges were being
            # logged fine, they just never surfaced on this page once
            # enough older students had accumulated 200+ rows between
            # them.
            # Excludes demo -- it now has its own Demo Usage tab with a
            # "View" popup per session showing that exact same Q&A detail
            # (student_conversations() below), so it doesn't need to also
            # be mixed into the real-students feed here.
            cur.execute("""
                SELECT al.question, al.answer_text, to_char((al.created_at AT TIME ZONE 'UTC') AT TIME ZONE %s,'Mon DD HH24:MI') as ts,
                       s.first_name, s.last_name, s.email, s.id as sid
                FROM answer_logs al LEFT JOIN students s ON s.id = al.student_id
                WHERE s.is_demo IS NOT TRUE AND s.is_admin IS NOT TRUE OR s.id IS NULL
                ORDER BY al.created_at DESC LIMIT 200""", (viewer_zone(),))
            conversations = [
                {
                    "first_name": r.get("first_name", ""),
                    "last_name": r.get("last_name", ""),
                    "email": r.get("email", ""),
                    "question": r.get("question", ""),
                    "answer": r.get("answer_text", ""),
                    "ts": r.get("ts", ""),
                    "sid": r.get("sid"),
                }
                for r in cur.fetchall()
            ]


            cur.execute("SELECT major, COUNT(*) as n FROM students WHERE is_demo IS NOT TRUE AND is_admin IS NOT TRUE GROUP BY major ORDER BY n DESC")
            by_major = [dict(r) for r in cur.fetchall()]
            page_distribution = get_page_distribution(cur)
            cur.execute("SELECT classification, COUNT(*) as n FROM students WHERE is_demo IS NOT TRUE AND is_admin IS NOT TRUE GROUP BY classification ORDER BY n DESC")
            by_class = [dict(r) for r in cur.fetchall()]

            # documents.student_id is NULL for global reference docs (not
            # owned by any student), which still belong in this chart --
            # only a demo account's own seeded/uploaded docs are excluded.
            cur.execute("""
                SELECT d.course, COUNT(*) as n FROM documents d LEFT JOIN students s ON s.id = d.student_id
                WHERE s.is_demo IS NOT TRUE AND s.is_admin IS NOT TRUE OR s.id IS NULL
                GROUP BY d.course ORDER BY n DESC""")
            by_course = [dict(r) for r in cur.fetchall()]


            cur.execute("""SELECT COUNT(*) as n FROM deadlines d JOIN students s ON s.id = d.student_id
                           WHERE d.due_date >= (NOW() AT TIME ZONE %s)::date AND d.status IS DISTINCT FROM 'superseded' AND s.is_demo IS NOT TRUE AND s.is_admin IS NOT TRUE""",
                        (config.APP_TIMEZONE,))
            total_deadlines = cur.fetchone()["n"]

            insights = compute_engagement_insights(cur)
            token_totals = get_total_token_usage(cur)
            admin_usage = get_admin_token_usage(cur)
            all_usage = get_all_token_usage(cur)
            demo_usage = get_demo_usage_stats(cur)
            demo_sessions = get_demo_session_summaries(cur)

        return jsonify({
            "total_students": total_s,
            "total_questions": total_q,
            "total_uploads": total_up,
            "total_deadlines": total_deadlines,
            "students": students,
            "conversations": conversations,
            "by_major": by_major,
            "page_distribution": page_distribution,
            "by_class": by_class,
            "by_course": by_course,
            "demo_usage": demo_usage,
            "demo_sessions": demo_sessions,
            **insights,  # includes total_sessions
            **token_totals,
            **admin_usage,
            **all_usage,
        })
    except Exception as e:
        log_error("admin.analytics_data_full", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/student-conversations/<int:sid>")
@admin_required
def student_conversations(sid):
    try:
        if not config.DB_URL: return jsonify({"error": "No database"}), 500
        with db_cursor() as cur:
            # Reads from answer_logs rather than reconstructing from paired
            # question_asked/answer_given events — answer_logs already has the
            # full question and answer together on one row per exchange (no
            # fragile sequential pairing needed), and it's the only place that
            # still holds the full answer text (see the comment in chat.py's
            # log_event("answer_given", ...) call for why).
            cur.execute("""
                SELECT question, answer_text, to_char((created_at AT TIME ZONE 'UTC') AT TIME ZONE %s,'Mon DD HH24:MI') as ts
                FROM answer_logs
                WHERE student_id=%s
                ORDER BY created_at ASC""", (viewer_zone(), sid))
            conversations = [
                {"question": r["question"], "answer": r["answer_text"],
                 "ts": r["ts"]}
                for r in cur.fetchall()
            ]
            pages = get_page_time_breakdown(cur, sid)
        return jsonify({"conversations": conversations, "pages": pages})
    except Exception as e:
        log_error("admin.student_conversations", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/student-page-time/<int:sid>")
@admin_required
def student_page_time(sid):
    try:
        if not config.DB_URL: return jsonify({"error": "No database"}), 500
        with db_cursor() as cur:
            return jsonify(get_page_time_by_session(cur, sid))
    except Exception as e:
        log_error("admin.student_page_time", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/analytics-waitlist")
@admin_required
def analytics_waitlist():
    """Beta capacity (accounts used vs. MAX_REGISTRATIONS) plus everyone on
    the waitlist, newest first."""
    try:
        if not config.DB_URL: return jsonify({"error": "No database"}), 500
        with db_cursor() as cur:
            cur.execute("""SELECT email FROM students
                           WHERE is_demo IS NOT TRUE AND is_admin IS NOT TRUE AND account_deleted_at IS NULL AND anonymized_at IS NULL""")
            used = sum(1 for r in cur.fetchall() if (r["email"] or "").lower() not in config.ADMIN_EMAILS)
            cur.execute("""SELECT email, first_name, university, to_char((created_at AT TIME ZONE 'UTC') AT TIME ZONE %s, 'Mon DD, YYYY') AS joined
                           FROM waitlist ORDER BY created_at DESC""", (viewer_zone(),))
            rows = [dict(r) for r in cur.fetchall()]
        return jsonify({"used": used, "cap": config.MAX_REGISTRATIONS, "waitlist": rows})
    except Exception as e:
        log_error("admin.analytics_waitlist", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/analytics-waitlist/remove", methods=["POST"])
@admin_required
def analytics_waitlist_remove():
    try:
        email = ((request.get_json() or {}).get("email") or "").strip().lower()
        if not email:
            return jsonify({"error": "Missing email"}), 400
        with db_cursor(commit=True) as cur:
            cur.execute("DELETE FROM waitlist WHERE email=%s", (email,))
        return jsonify({"success": True})
    except Exception as e:
        log_error("admin.analytics_waitlist_remove", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/analytics-insights-extra")
@admin_required
def analytics_insights_extra():
    try:
        if not config.DB_URL: return jsonify({"error": "No database"}), 500
        with db_cursor() as cur:
            data = get_insights_extra(cur)
        return jsonify(data)
    except Exception as e:
        log_error("admin.analytics_insights_extra", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/admin-schools", methods=["GET", "POST"])
@admin_page_required
def schools_page():
    """Lets an administrator check, and remove, each school's crisis number."""
    try:
        if request.method == "POST":
            school = request.form.get("school", "")
            if "map_url" in request.form:
                if not set_map(school, request.form["map_url"]):
                    return redirect("/admin-schools?bad_map=1")
            else:
                remove_crisis_number(school)
            return redirect("/admin-schools")
        return render_template("admin_schools.html", s=g.student, active="admin", schools=schools_in_use(),
                               bad_map=request.args.get("bad_map"))
    except Exception as e:
        log_error("admin.schools_page", e)
        return "<h2>Something went wrong</h2><p>Please try again.</p>", 500


@bp.route("/analytics-export.csv")
@admin_required
def analytics_export_csv():
    """Per-student engagement spreadsheet. Anonymized (student codes,
    no names or emails) unless ?anonymize=0."""
    import csv
    import io
    from flask import Response
    try:
        if not config.DB_URL: return jsonify({"error": "No database"}), 500
        anonymize = request.args.get("anonymize", "1") != "0"
        with db_cursor() as cur:
            rows = get_export_rows(cur, anonymize=anonymize)
        log_event(g.student["id"], "quality_export", {"kind": "engagement_csv", "anonymized": anonymize,
                                                       "rows": len(rows)})
        buf = io.StringIO()
        if rows:
            w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        name = "wink_engagement_anonymized.csv" if anonymize else "wink_engagement_identified.csv"
        return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename={name}",
                                 "Cache-Control": "no-store"})
    except Exception as e:
        log_error("admin.analytics_export_csv", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/toggle-student-active", methods=["POST"])
@admin_required
def toggle_student_active():
    try:
        s = g.student
        if not config.DB_URL: return jsonify({"error": "No database"}), 500
        data = request.get_json() or {}
        target_id = data.get("student_id")
        if not target_id:
            return jsonify({"error": "Missing student_id"}), 400
        if str(target_id) == str(s["id"]):
            return jsonify({"error": "You can't suspend your own admin account."}), 400
        with db_cursor(commit=True) as cur:
            cur.execute("SELECT id, is_active FROM students WHERE id=%s", (target_id,))
            target = cur.fetchone()
            if not target:
                return jsonify({"error": "Student not found"}), 404
            new_active = not target["is_active"]
            cur.execute("UPDATE students SET is_active=%s WHERE id=%s", (new_active, target_id))
        log_event(s["id"], "student_suspended" if not new_active else "student_reactivated", {"target_id": target_id})
        return jsonify({"success": True, "is_active": new_active})
    except Exception as e:
        log_error("admin.toggle_student_active", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/manually-verify-student", methods=["POST"])
@admin_required
def manually_verify_student():
    """Safety-net fallback for when verification email genuinely can't reach
    a student (SMTP/SES misconfigured or delayed, a school spam filter, a
    typo'd address they've since fixed another way) — lets an admin unblock
    a real student's own account without impersonating them or bypassing
    anything else (password, ownership of the account, etc. are untouched).
    Distinct from account-level admin actions like suspend/anonymize above:
    this only ever flips email_verified, nothing else about the account."""
    try:
        s = g.student
        if not config.DB_URL: return jsonify({"error": "No database"}), 500
        data = request.get_json() or {}
        target_id = data.get("student_id")
        if not target_id:
            return jsonify({"error": "Missing student_id"}), 400
        with db_cursor(commit=True) as cur:
            cur.execute("SELECT id, email_verified FROM students WHERE id=%s", (target_id,))
            target = cur.fetchone()
            if not target:
                return jsonify({"error": "Student not found"}), 404
            if target["email_verified"]:
                return jsonify({"success": True, "already_verified": True})
            cur.execute("UPDATE students SET email_verified=TRUE, verification_token=NULL WHERE id=%s", (target_id,))
        log_event(target_id, "email_verified", {"method": "admin_manual", "admin_id": s["id"]})
        log_event(s["id"], "student_manually_verified", {"target_id": target_id})
        return jsonify({"success": True})
    except Exception as e:
        log_error("admin.manually_verify_student", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/anonymize-student", methods=["POST"])
@admin_required
def anonymize_student():
    """Manually triggered, no fixed schedule — see anonymize_student_record()
    in services/analytics.py (shared with a student's own account deletion)
    for exactly what this does and doesn't scrub."""
    try:
        s = g.student
        if not config.DB_URL: return jsonify({"error": "No database"}), 500
        data = request.get_json() or {}
        target_id = data.get("student_id")
        if not target_id:
            return jsonify({"error": "Missing student_id"}), 400
        if str(target_id) == str(s["id"]):
            return jsonify({"error": "You can't anonymize your own admin account."}), 400
        with db_cursor() as cur:
            cur.execute("SELECT id, anonymized_at FROM students WHERE id=%s", (target_id,))
            target = cur.fetchone()
        if not target:
            return jsonify({"error": "Student not found"}), 404
        if target["anonymized_at"]:
            return jsonify({"error": "This student has already been anonymized."}), 400
        label = anonymize_student_record(target_id)
        if not label:
            return jsonify({"error": "Could not anonymize this student."}), 500
        log_event(s["id"], "student_anonymized", {"target_id": target_id})
        return jsonify({"success": True, "label": label})
    except Exception as e:
        log_error("admin.anonymize_student", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/delete-student", methods=["POST"])
@admin_required
def delete_student():
    """Permanently and irreversibly removes a student row from the database
    (not the same as Anonymize, which keeps a scrubbed usage record). Every table with a foreign key to students.id cascades on
    delete; events and document_chunks (no FK) are deleted explicitly, so
    nothing of the student is left in the usage statistics.

    Intended for test/junk accounts (e.g. so a real email can be reused to
    register again), NOT for real students; use Anonymize for
    them. As an extra guard against fat-fingering a real student, the
    caller must echo back the target's exact email.
    """
    try:
        s = g.student
        if not config.DB_URL: return jsonify({"error": "No database"}), 500
        data = request.get_json() or {}
        target_id = data.get("student_id")
        confirm_email = (data.get("confirm_email") or "").strip().lower()
        if not target_id:
            return jsonify({"error": "Missing student_id"}), 400
        if str(target_id) == str(s["id"]):
            return jsonify({"error": "You can't delete your own admin account."}), 400
        with db_cursor() as cur:
            cur.execute("SELECT id, email FROM students WHERE id=%s", (target_id,))
            target = cur.fetchone()
        if not target:
            return jsonify({"error": "Student not found"}), 404
        if not confirm_email or confirm_email != target["email"].strip().lower():
            return jsonify({"error": "Typed email doesn't match this student's email."}), 400
        with db_cursor(commit=True) as cur:
            # events and document_chunks have no foreign key to students,
            # so remove them explicitly: a deleted student's activity must
            # not linger in any usage statistic.
            cur.execute("DELETE FROM events WHERE student_id=%s", (target_id,))
            cur.execute("DELETE FROM document_chunks WHERE student_id=%s", (target_id,))
            cur.execute("DELETE FROM students WHERE id=%s", (target_id,))
        log_event(s["id"], "student_deleted", {"target_id": target_id, "target_email": target["email"]})
        return jsonify({"success": True, "email": target["email"]})
    except Exception as e:
        log_error("admin.delete_student", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/purge-old-demo-data", methods=["POST"])
@admin_required
def purge_old_demo_data():
    """Deletes every demo account, and its usage history, from before
    today (see purge_demo_data_before_today() for exactly what that
    covers) so the Demo tab's totals stop being dominated by old
    development/testing runs once real student activity starts. Today's
    demo activity is always kept. Irreversible, so requires the same
    typed-confirmation phrase every time, same spirit as Delete Student's
    typed-email guard."""
    try:
        s = g.student
        if not config.DB_URL: return jsonify({"error": "No database"}), 500
        data = request.get_json() or {}
        if (data.get("confirm") or "").strip().upper() != "PURGE":
            return jsonify({"error": "Type PURGE to confirm."}), 400
        with db_cursor(commit=True) as cur:
            counts = purge_demo_data_before_today(cur)
        log_event(s["id"], "demo_data_purged", counts)
        return jsonify({"success": True, **counts})
    except Exception as e:
        log_error("admin.purge_old_demo_data", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/health-data")
@admin_required
def health_data():
    """JSON companion to /health-page — same underlying checks, admin-only
    like the human page, both sharing one source of truth in
    services/health.py."""
    try:
        checks = run_health_checks()
        return jsonify({
            "overall": overall_status(checks),
            "checks": [{"name": name, "status": status, "detail": detail} for name, (status, detail) in checks.items()],
        })
    except Exception as e:
        log_error("admin.health_data", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/email-suppressions")
@admin_required
def email_suppressions():
    """Lists addresses WINK will no longer send to, due to a prior hard
    bounce or spam complaint reported by AWS SES — visible so you can see
    who's affected and, if warranted (e.g. a student fixed a full mailbox),
    manually clear one via the endpoint below."""
    try:
        if not config.DB_URL: return jsonify({"error": "No database"}), 500
        with db_cursor() as cur:
            cur.execute("SELECT email, reason, created_at FROM email_suppressions ORDER BY created_at DESC LIMIT 500")
            rows = [dict(r) for r in cur.fetchall()]
        for r in rows:
            r["created_at"] = r["created_at"].isoformat() if r["created_at"] else None
        return jsonify({"suppressions": rows})
    except Exception as e:
        log_error("admin.email_suppressions", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/email-suppressions/remove", methods=["POST"])
@admin_required
def remove_email_suppression():
    try:
        s = g.student
        if not config.DB_URL: return jsonify({"error": "No database"}), 500
        data = request.get_json() or {}
        email = (data.get("email") or "").strip().lower()
        if not email:
            return jsonify({"error": "Missing email"}), 400
        with db_cursor(commit=True) as cur:
            cur.execute("DELETE FROM email_suppressions WHERE email=%s RETURNING email", (email,))
            row = cur.fetchone()
        if not row:
            return jsonify({"error": "That address wasn't on the suppression list."}), 404
        log_event(s["id"], "email_suppression_removed", {"email": email})
        return jsonify({"success": True})
    except Exception as e:
        log_error("admin.remove_email_suppression", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/admin-page")
@admin_page_required
def admin_hub():
    try:
        s = g.student
        log_event(s["id"], "page_view", {"page": "admin_hub"})
        return render_template("admin_hub.html", s=s, active="admin")
    except Exception as e:
        log_error("admin.admin_hub", e)
        return f"<h2>Something went wrong</h2><p>Please try again, or <form method='POST' action='/logout' style='display:inline'><input type='hidden' name='csrf_token' value='{generate_csrf_token()}'><button type='submit' style='background:none;border:none;padding:0;color:#0645AD;text-decoration:underline;cursor:pointer;font:inherit;'>log out</button></form> and back in.</p>", 500
