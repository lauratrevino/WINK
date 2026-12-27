from flask import Blueprint, Response, g, jsonify, render_template, request

from .. import config
from ..errors import log_error
from ..extensions import generate_csrf_token
from ..security import admin_page_required, admin_required
from ..services import answer_log
from ..services.analytics import log_event
from ..services.deadlines import get_deadline_confirmation_stats

bp = Blueprint("quality", __name__)


@bp.route("/answer-quality")
@admin_page_required
def quality_dashboard():
    try:
        return render_template(
            "answer_quality.html",
            s=g.student,
            admin_email=config.ADMIN_EMAIL,
            active="quality",
            config_snapshot=answer_log.get_config_snapshot(),
            answer_stats=answer_log.get_answer_log_stats(),
            deadline_stats=get_deadline_confirmation_stats(),
            export_history=answer_log.get_export_history(),
        )
    except Exception as e:
        log_error("quality.quality_dashboard", e)
        return f"<h2>Something went wrong</h2><p>Please try again, or <form method='POST' action='/logout' style='display:inline'><input type='hidden' name='csrf_token' value='{generate_csrf_token()}'><button type='submit' style='background:none;border:none;padding:0;color:#0645AD;text-decoration:underline;cursor:pointer;font:inherit;'>log out</button></form> and back in.</p>", 500


@bp.route("/answer-quality/export-full.json")
@admin_required
def export_full_json():
    """Every logged exchange, for content analysis."""
    if not config.ALLOW_FULL_EXPORT:
        abort(404)
    try:
        rows = answer_log.get_full_sample()
        log_event(g.student["id"], "quality_export", {
            "export_type": "full_json", "row_count": len(rows), "exported_by": g.student["email"],
        })
        return jsonify({"answers": rows})
    except Exception as e:
        log_error("quality.export_full_json", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/answer-quality/export-full.csv")
@admin_required
def export_full_csv():
    """Same full corpus as export_full_json(), as CSV — the format most
    content-analysis tools (NVivo, Atlas.ti, Excel) actually want."""
    import csv
    import io
    if not config.ALLOW_FULL_EXPORT:
        abort(404)
    try:
        rows = answer_log.get_full_sample()
        log_event(g.student["id"], "quality_export", {
            "export_type": "full_csv", "row_count": len(rows), "exported_by": g.student["email"],
        })
        buf = io.StringIO()
        fieldnames = ["id", "student_id", "created_at", "question", "answer_text", "model",
                      "retrieval_backend", "chunk_count", "document_ids", "latency_ms",
                      "prompt_version", "retrieved_context", "unverified_citations",
                      ]
        writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            r = dict(r)
            r["document_ids"] = ",".join(str(d) for d in (r.get("document_ids") or []))
            r["unverified_citations"] = ",".join(r.get("unverified_citations") or [])
            writer.writerow(r)
        resp = Response(buf.getvalue(), mimetype="text/csv")
        resp.headers["Content-Disposition"] = 'attachment; filename="wink_answers_full_export.csv"'
        return resp
    except Exception as e:
        log_error("quality.export_full_csv", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500
