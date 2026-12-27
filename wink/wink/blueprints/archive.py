import tempfile
import time

from flask import Blueprint, g, render_template, request, send_file, session

from ..errors import log_error
from ..security import admin_page_required
from ..services.archive import erase_all, write_archive

bp = Blueprint("archive", __name__)

CONFIRM_PHRASE = "ERASE WINK"
ARCHIVE_VALID_SECONDS = 60 * 60


def _page(message="", status=200):
    return render_template("archive.html", message=message, active="admin", s=g.student), status


@bp.route("/admin-archive")
@admin_page_required
def archive_page():
    return _page()


@bp.route("/admin-archive/download", methods=["POST"])
@admin_page_required
def download():
    target = tempfile.TemporaryFile()
    try:
        write_archive(target)
    except Exception as e:
        target.close()
        log_error("archive.download", e)
        return _page("The archive could not be made. Nothing was changed.", 500)
    target.seek(0)
    session["archived_at"] = time.time()
    return send_file(target, mimetype="application/zip", as_attachment=True,
                     download_name=time.strftime("WINK_archive_%Y-%m-%d_%H%M.zip"))


@bp.route("/admin-archive/erase", methods=["POST"])
@admin_page_required
def erase():
    if time.time() - session.get("archived_at", 0) >= ARCHIVE_VALID_SECONDS:
        return _page("Download a new archive first.", 400)
    if request.form.get("confirm", "").strip() != CONFIRM_PHRASE:
        return _page(f"Type {CONFIRM_PHRASE} exactly. Nothing was erased.", 400)
    try:
        erase_all()
    except Exception as e:
        log_error("archive.erase", e)
        return _page("Something went wrong. Check the Render logs before trying again.", 500)
    session.pop("archived_at", None)
    return _page("Done. Only the demo and your admin login are left.")
