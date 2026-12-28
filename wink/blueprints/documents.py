import logging
import os
import uuid

from flask import Blueprint, abort, current_app, g, jsonify, render_template, request, send_file
from werkzeug.exceptions import HTTPException
from werkzeug.utils import secure_filename

from .. import config
from ..errors import log_error
from ..extensions import generate_csrf_token, db_cursor, run_in_background
from ..security import login_required, page_login_required, admin_required, file_signature_valid, rate_limited, verified_required
from ..services.demo import DEMO_MAX_FILE_BYTES, DEMO_MAX_UPLOADS, doc_limit
from .chat import check_demo_ai_budget
from ..services.analytics import log_event
from ..services.course_colors import ensure_course_colors, purge_course_data_if_gone
from ..services.vision import vision_available
from ..services.deadlines import extract_deadlines, insert_deadlines
from ..services.documents import (read_status, 
    extract_text, get_docs, get_global_docs, group_docs_by_course,
    invalidate_global_docs_cache, invalidate_student_docs_cache,
    store_document_chunks,
)

from ..services.semester import past_documents, start_new_semester

bp = Blueprint("documents", __name__)
logger = logging.getLogger(__name__)


@bp.route("/course-colors")
@login_required
def course_colors():
    s = g.student
    docs = get_docs(s["id"])
    course_names = sorted({(d.get("course") or "").strip() for d in docs
                            if (d.get("course") or "").strip()}, key=str.lower)
    colors = ensure_course_colors(s["id"], course_names)
    return jsonify({"colors": colors, "courses": course_names})


@bp.route("/documents")
@page_login_required
def documents_page():
    try:
        s = g.student
        docs = get_docs(s["id"])
        grouped_docs = group_docs_by_course(docs)
        course_names = sorted({(d.get("course") or "").strip() for d in docs
                                if (d.get("course") or "").strip()}, key=str.lower)
        course_colors = ensure_course_colors(s["id"], course_names)
        log_event(s["id"], "page_view", {"page": "documents"})
        return render_template("documents.html", s=s, admin_email=config.ADMIN_EMAIL, docs=docs,
                               grouped_docs=grouped_docs, known_courses=course_names,
                               course_colors=course_colors,
                               active="documents", max_docs=doc_limit(s, docs),
                               past=past_documents(s["id"]))
    except Exception as e:
        log_error("documents.documents", e)
        return f"<h2>Something went wrong</h2><p>Please try again, or <form method='POST' action='/logout' style='display:inline'><input type='hidden' name='csrf_token' value='{generate_csrf_token()}'><button type='submit' style='background:none;border:none;padding:0;color:#0645AD;text-decoration:underline;cursor:pointer;font:inherit;'>log out</button></form> and back in.</p>", 500


@bp.route("/documents/<int:doc_id>/file")
@login_required
def download_file(doc_id):
    try:
        s = g.student
        if not config.DB_URL:
            abort(404)
        with db_cursor() as cur:
            cur.execute("SELECT filename, orig_name FROM documents WHERE id=%s AND student_id=%s", (doc_id, s["id"]))
            doc = cur.fetchone()
        if not doc:
            abort(404)
        fp = os.path.join(config.UPLOAD_FOLDER, str(s["id"]), doc["filename"])
        if not os.path.exists(fp):
            log_error("documents.download_file",
                      Exception(f"Original file missing on disk for document {doc_id} "
                                f"(student {s['id']}) — extracted text still exists in the database, "
                                f"but the uploaded file itself is gone from storage. This usually means "
                                f"uploads aren't on persistent storage and were lost on a redeploy/restart."))
            return jsonify({"error": "The original file for this document is no longer available "
                                      "(it may have been lost during a server restart). WINK can still "
                                      "answer questions using the text that was already extracted from it — "
                                      "you may want to re-upload it to restore the downloadable original."}), 404
        return send_file(fp, as_attachment=False, download_name=doc["orig_name"])
    except HTTPException:
        raise
    except Exception as e:
        log_error("documents.download_file", e)
        abort(500)


@bp.route("/upload", methods=["POST"])
@login_required
@verified_required
def upload_file():
    try:
        s = g.student
        wait = rate_limited(f"upload:{s['id']}", max_calls=60, window_seconds=60)  # anti-bot ceiling only
        if wait:
            return jsonify({"error": "Too many uploads in a row — please wait a moment.", "retry_after": wait}), 429
        if "file" not in request.files:
            return jsonify({"error": "No file"}), 400
        file = request.files["file"]
        temporary = request.form.get("temporary", "").strip().lower() == "true"
        if not file or not file.filename:
            return jsonify({"error": "No file selected"}), 400
        ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
        if ext not in config.ALLOWED_EXT:
            return jsonify({"error": f"File type .{ext} not allowed"}), 400
        if not file_signature_valid(file, ext):
            return jsonify({"error": f"This file doesn't look like a valid .{ext} file — it may be corrupted or mislabeled."}), 400

        if s.get("is_demo"):
            file.stream.seek(0, os.SEEK_END)
            size = file.stream.tell()
            file.stream.seek(0)
            if size > DEMO_MAX_FILE_BYTES:
                return jsonify({"error": "Demo files can be up to 10 MB each."}), 400
            if not temporary:
                with db_cursor() as cur:
                    cur.execute("""SELECT COUNT(*) AS n FROM documents WHERE student_id=%s
                                   AND filename NOT LIKE %s AND lower(orig_name) != lower(%s)""",
                                (s["id"], f"demo_{s['id']}_%", file.filename))
                    if cur.fetchone()["n"] >= DEMO_MAX_UPLOADS:
                        return jsonify({"error": f"The demo holds {DEMO_MAX_UPLOADS} of your own files. "
                                                 "Delete one to add another."}), 400

        if temporary:
            blocked = check_demo_ai_budget(s)
            if blocked:
                return blocked
            tmp_name = f"{uuid.uuid4().hex[:8]}_{secure_filename(file.filename)}"
            tmp_path = os.path.join(config.UPLOAD_FOLDER, tmp_name)
            try:
                file.save(tmp_path)
                content = extract_text(tmp_path, file.filename)
            finally:
                if os.path.exists(tmp_path):
                    try: os.remove(tmp_path)
                    except Exception as e: log_error("documents.upload.tmp_cleanup", e)
            if read_status(content) == "failed":
                return jsonify({"error": "WINK couldn't read that file. Try a clearer copy or a different format."}), 400
            content = content[:config.MAX_TEMP_DOC_CHARS]
            log_event(s["id"], "temp_file_used", {"name": file.filename, "chars": len(content)})
            return jsonify({
                "success": True, "temporary": True,
                "name": file.filename, "content": content,
                "chars_extracted": len(content),
                "no_ocr_warning": ext in config.IMAGE_EXTS and not vision_available()
            })

        course = request.form.get("course", "").strip()[:100]
        crn = request.form.get("crn", "").strip()[:30]
        if not course:
            return jsonify({"error": "Please enter a course name."}), 400
        if not crn:
            return jsonify({"error": "Please enter a CRN#."}), 400
        doc_type = (request.form.get("doc_type") or "other").strip().lower()
        if doc_type not in config.DOC_TYPES:
            return jsonify({"error": "Invalid document type."}), 400

        blocked = check_demo_ai_budget(s)  # reading a file uses the AI
        if blocked:
            return blocked

        existing = None
        if config.DB_URL:
            with db_cursor() as cur:
                # Serializes concurrent uploads from the same student for the
                # rest of this transaction — without this, two uploads landing
                # at the same instant (e.g. two browser tabs) could both see
                # "19 of 20 documents" and both proceed, silently exceeding the
                # cap. Same pattern already used for rate limiting in
                # security.py; released automatically on commit/rollback.
                cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"upload-count:{s['id']}",))
                cur.execute("""SELECT id, filename, content FROM documents
                               WHERE student_id=%s AND lower(course)=lower(%s)
                               AND crn=%s AND lower(orig_name)=lower(%s)""",
                            (s["id"], course, crn, file.filename))
                existing = cur.fetchone()
                if not existing:
                    cur.execute("SELECT COUNT(*) as n FROM documents WHERE student_id=%s", (s["id"],))
                    count = cur.fetchone()["n"]
                    if count >= config.MAX_DOCS_PER_STUDENT:
                        return jsonify({
                            "error": f"You've reached the {config.MAX_DOCS_PER_STUDENT}-document limit. "
                                     f"Delete a document before uploading a new one."
                        }), 400

        # Save and extract the NEW file first, under its own fresh filename —
        # only once that's fully succeeded (and inserted into the database
        # below) do we touch the old file/row. This way, a failure partway
        # through (a bad extraction, a DB error, a disk error) can never leave
        # a student with neither the old document nor the new one.
        folder = os.path.join(config.UPLOAD_FOLDER, str(s["id"]))
        os.makedirs(folder, exist_ok=True)
        orig = file.filename
        saved = f"{uuid.uuid4().hex[:8]}_{secure_filename(orig)}"
        path = os.path.join(folder, saved)
        new_doc_id = None
        replaced = False
        try:
            file.save(path)
            size = os.path.getsize(path)
            content = extract_text(path, orig)
            logger.info("UPLOAD: %s → %d chars extracted", orig, len(content))
            if existing and read_status(content) == "failed" and read_status(existing.get("content")) != "failed":
                os.remove(path)
                return jsonify({"error": "WINK couldn't read the new file, so your earlier copy was kept."}), 400
            if config.DB_URL:
                with db_cursor(commit=True) as cur:
                    cur.execute("""INSERT INTO documents
                                   (student_id,filename,orig_name,course,crn,size_bytes,content,doc_type)
                                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                                (s["id"], saved, orig, course, crn, size, content, doc_type))
                    new_doc_id = cur.fetchone()["id"]
                    if existing:
                        # The new document is safely inserted — now it's safe to remove
                        # the old one it's replacing.
                        # Finished work follows the new file.
                        cur.execute("UPDATE deadlines SET document_id=%s WHERE completed IS TRUE AND document_id=%s",
                                    (new_doc_id, existing["id"]))
                        cur.execute("DELETE FROM documents WHERE id=%s", (existing["id"],))
                        replaced = True
                # Only now that the change is saved is the old file removed.
                if replaced:
                    old_fp = os.path.join(folder, existing["filename"])
                    if os.path.exists(old_fp):
                        try: os.remove(old_fp)
                        except Exception as e: log_error("documents.upload.replace_cleanup", e)
                store_document_chunks(new_doc_id, s["id"], s.get("university"), course, orig, content)
        except Exception:
            # The file was saved to disk but something after that failed
            # (extraction, the DB insert, chunk storage) before a document
            # row exists to reference it — without this, that file sits on
            # disk forever with nothing pointing to it. Only clean it up on
            # the NEW file's own path; a failure after the old file was
            # already deleted above is a separate, rarer case not handled
            # here (the new insert already committed by that point).
            if os.path.exists(path) and new_doc_id is None:
                try: os.remove(path)
                except Exception as e: log_error("documents.upload.orphan_cleanup", e)
            raise

        # Deadline extraction is an Anthropic API call (frequently several
        # seconds) — previously ran inline, meaning every single-document
        # upload held its gunicorn worker thread (and its checked-out DB
        # connection) hostage for that whole call. Fine at low volume;
        # at thousands of concurrent uploads that's exactly the kind of
        # thing that exhausts worker threads/DB pool slots under load. The
        # document itself is already fully saved and usable by the time
        # the response returns below — this only affects when its
        # deadlines show up on the calendar, by (typically) a few seconds.
        # deadlines_found was previously returned here but nothing in the
        # frontend reads it (documents.html's upload handler only checks
        # `data.error`/`data.docs`), so it's dropped rather than reported
        # as 0/stale.
        if new_doc_id and content and config.DB_URL:
            def _extract_and_insert(student_id, doc_id, course_label, doc_content):
                deadlines = extract_deadlines(doc_content, student_id=student_id)
                if deadlines:
                    insert_deadlines(student_id, doc_id, course_label, deadlines)
            run_in_background(current_app._get_current_object(), _extract_and_insert,
                               s["id"], new_doc_id, course, content)

        log_event(s["id"], "file_replaced" if replaced else "file_uploaded",
                  {"name": orig, "course": course, "crn": crn, "chars": len(content)})
        invalidate_student_docs_cache(s["id"])
        return jsonify({
            "success": True, "docs": get_docs(s["id"]), "chars_extracted": len(content),
            "replaced": replaced,
            "no_ocr_warning": ext in config.IMAGE_EXTS and not vision_available()
        })
    except Exception as e:
        log_error("documents.upload", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/delete-file", methods=["POST"])
@login_required
def delete_file():
    try:
        s = g.student
        doc_id = (request.get_json() or {}).get("doc_id")
        if config.DB_URL and doc_id:
            with db_cursor(commit=True) as cur:
                cur.execute("SELECT filename, orig_name, course FROM documents WHERE id=%s AND student_id=%s", (doc_id, s["id"]))
                doc = cur.fetchone()
                if doc:
                    fp = os.path.join(config.UPLOAD_FOLDER, str(s["id"]), doc["filename"])
                    if os.path.exists(fp): os.remove(fp)
                    cur.execute("UPDATE deadlines SET document_id=NULL WHERE completed IS TRUE AND document_id=%s", (doc_id,))
                    cur.execute("DELETE FROM documents WHERE id=%s", (doc_id,))
            if doc:
                log_event(s["id"], "file_deleted", {"doc_id": doc_id, "name": doc["orig_name"]})
                purge_course_data_if_gone(s["id"], doc["course"])
        invalidate_student_docs_cache(s["id"])
        return jsonify({"success": True, "docs": get_docs(s["id"])})
    except Exception as e:
        log_error("documents.delete", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/global-documents")
@admin_required
def list_global_documents():
    university = request.args.get("university", "").strip()
    return jsonify({"docs": get_global_docs(university or None)})


def _assign_global_deadlines_in_background(new_doc_id, content, university, label, orig, triggered_by_id):
    """Runs the AI deadline extraction and per-student deadline insertion for
    a just-uploaded global document, off the request thread. This is the
    part that scales with student count and involves an AI call — for a
    large "ALL universities" upload with many students, doing this inline
    could make the admin's upload request run long enough to approach the
    Gunicorn request timeout. The document itself (saved, extracted, chunked)
    is already fully usable for retrieval by the time this starts; this
    thread only handles pre-populating deadlines from it.

    Runs via the shared bg_executor (see run_in_background), which already
    supplies the app context get_db() needs — no bare background thread
    here, and no unbounded thread creation under a burst of admin uploads."""
    try:
        deadlines = extract_deadlines(content, student_id=triggered_by_id)
        if not deadlines:
            return
        with db_cursor() as cur:
            # Only assign to students who can actually receive/see them — a
            # suspended or self-deleted account shouldn't accumulate new
            # deadlines from material uploaded after they left.
            if university == "ALL":
                cur.execute("SELECT id FROM students WHERE is_active IS TRUE AND account_deleted_at IS NULL")
            else:
                cur.execute("""SELECT id FROM students WHERE lower(university)=lower(%s)
                               AND is_active IS TRUE AND account_deleted_at IS NULL""", (university,))
            student_ids = [r["id"] for r in cur.fetchall()]
        for student_id in student_ids:
            insert_deadlines(student_id, new_doc_id, label, deadlines)
        logger.info(
            "GLOBAL UPLOAD (background): %s (%s) → %d deadline(s) applied to %d student(s)",
            orig, university, len(deadlines), len(student_ids),
        )
    except Exception as e:
        log_error("documents.global_upload_background_deadlines", e, document_id=new_doc_id)


@bp.route("/upload-global", methods=["POST"])
@admin_required
def upload_global_document():
    try:
        s = g.student
        if "file" not in request.files:
            return jsonify({"error": "No file"}), 400
        file = request.files["file"]
        label = request.form.get("label", "").strip()[:100] or "General"
        university = request.form.get("university", "").strip()
        if university.strip().lower() == "all":
            university = "ALL"
        if not university:
            return jsonify({"error": "Please choose which university this document applies to, or select All Universities."}), 400
        if university != "ALL" and university not in config.UNIVERSITIES:
            return jsonify({"error": "Please choose a valid university from the list, or select All Universities."}), 400
        if not file or not file.filename:
            return jsonify({"error": "No file selected"}), 400
        ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
        if ext not in config.ALLOWED_EXT:
            return jsonify({"error": f"File type .{ext} not allowed"}), 400
        if not file_signature_valid(file, ext):
            return jsonify({"error": f"This file doesn't look like a valid .{ext} file — it may be corrupted or mislabeled."}), 400

        folder = os.path.join(config.UPLOAD_FOLDER, "global")
        os.makedirs(folder, exist_ok=True)

        existing = None
        if config.DB_URL:
            with db_cursor() as cur:
                cur.execute("""SELECT id, filename FROM documents
                               WHERE student_id IS NULL AND lower(university)=lower(%s)
                               AND lower(orig_name)=lower(%s)""",
                            (university, file.filename))
                existing = cur.fetchone()

        # Save and extract the NEW file first — only once it's successfully
        # saved, extracted, and inserted do we touch the old document/
        # deadlines it's replacing. Same reasoning as the per-student upload
        # fix: a failure partway through must never leave every student with
        # neither the old reference material nor the new.
        orig = file.filename
        saved = f"{uuid.uuid4().hex[:8]}_{secure_filename(orig)}"
        path = os.path.join(folder, saved)
        new_doc_id = None
        old_fp = None
        try:
            file.save(path)
            size = os.path.getsize(path)
            content = extract_text(path, orig)
            logger.info("GLOBAL UPLOAD: %s (%s) → %d chars extracted", orig, university, len(content))
            if config.DB_URL:
                with db_cursor(commit=True) as cur:
                    cur.execute("""INSERT INTO documents
                                   (student_id,filename,orig_name,course,crn,size_bytes,content,university)
                                   VALUES(NULL,%s,%s,%s,'',%s,%s,%s) RETURNING id""",
                                (saved, orig, label, size, content, university))
                    new_doc_id = cur.fetchone()["id"]
                    if existing:
                        cur.execute("UPDATE deadlines SET document_id=%s WHERE completed IS TRUE AND document_id=%s",
                                    (new_doc_id, existing["id"]))
                        cur.execute("DELETE FROM deadlines WHERE document_id=%s", (existing["id"],))
                        cur.execute("DELETE FROM documents WHERE id=%s", (existing["id"],))
                        old_fp = os.path.join(folder, existing["filename"])
                store_document_chunks(new_doc_id, None, university, label, orig, content)
        except Exception:
            # The new file was saved to disk but something after that
            # failed before a document row exists to reference it — clean
            # it up rather than leaving it orphaned. Only on the NEW
            # file's own path; new_doc_id being set means the insert (and
            # any old-row deletion) already committed successfully, so
            # there's nothing to undo at that point.
            if os.path.exists(path) and new_doc_id is None:
                try: os.remove(path)
                except Exception as e: log_error("documents.upload_global.orphan_cleanup", e)
            raise

        # Only delete the OLD file from disk after the transaction above
        # has actually committed — deleting it any earlier (e.g. inside
        # the same block as the DB changes, before commit) would mean a
        # later failure and rollback leaves the database still
        # referencing a file that's already gone from disk. This way, if
        # anything above failed, the old file was never touched at all.
        if old_fp and os.path.exists(old_fp):
            try: os.remove(old_fp)
            except Exception as e: log_error("documents.upload_global.replace_cleanup", e)

        if new_doc_id and content and config.DB_URL:
            run_in_background(current_app._get_current_object(),
                               _assign_global_deadlines_in_background,
                               new_doc_id, content, university, label, orig, s["id"])

        invalidate_global_docs_cache(None if university == "ALL" else university)
        log_event(s["id"], "global_file_uploaded",
                  {"name": orig, "label": label, "university": university, "chars": len(content)})
        return jsonify({"success": True, "docs": get_global_docs(university),
                        "chars_extracted": len(content),
                        "deadlines_processing": bool(new_doc_id and content)})
    except Exception as e:
        log_error("documents.global_upload", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/delete-global-document", methods=["POST"])
@admin_required
def delete_global_document():
    try:
        s = g.student
        data = request.get_json() or {}
        doc_id = data.get("doc_id")
        university = (data.get("university") or "").strip()
        if config.DB_URL and doc_id:
            doc = None
            with db_cursor(commit=True) as cur:
                cur.execute("SELECT filename, university FROM documents WHERE id=%s AND student_id IS NULL", (doc_id,))
                doc = cur.fetchone()
                if doc:
                    fp = os.path.join(config.UPLOAD_FOLDER, "global", doc["filename"])
                    if os.path.exists(fp): os.remove(fp)
                    cur.execute("UPDATE deadlines SET document_id=NULL WHERE completed IS TRUE AND document_id=%s", (doc_id,))
                    cur.execute("DELETE FROM documents WHERE id=%s", (doc_id,))
            if doc:
                invalidate_global_docs_cache(None if doc["university"] == "ALL" else doc["university"])
                log_event(s["id"], "global_file_deleted", {"doc_id": doc_id})
        return jsonify({"success": True, "docs": get_global_docs(university or None)})
    except Exception as e:
        log_error("documents.delete_global", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


@bp.route("/new-semester", methods=["POST"])
@login_required
def new_semester():
    s = g.student
    if s.get("is_demo"):
        return jsonify({"error": "This isn't available in the demo."}), 403
    try:
        moved = start_new_semester(s["id"])
        log_event(s["id"], "new_semester", {"files": moved})
        return jsonify({"success": True, "moved": moved})
    except Exception as e:
        log_error("documents.new_semester", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500


def _past_file(cur, doc_id):
    cur.execute("SELECT filename, orig_name FROM past_documents WHERE id=%s AND student_id=%s",
                (doc_id, g.student["id"]))
    return cur.fetchone()


@bp.route("/past-documents/<int:doc_id>/file")
@login_required
def download_past_file(doc_id):
    with db_cursor() as cur:
        doc = _past_file(cur, doc_id)
    if not doc:
        abort(404)
    path = os.path.join(config.UPLOAD_FOLDER, str(g.student["id"]), doc["filename"])
    if not os.path.exists(path):
        abort(404)
    return send_file(path, as_attachment=True, download_name=doc["orig_name"])


@bp.route("/delete-past-file", methods=["POST"])
@login_required
def delete_past_file():
    doc_id = (request.get_json(silent=True) or {}).get("doc_id")
    if not isinstance(doc_id, int):
        return jsonify({"error": "Not found"}), 404
    try:
        with db_cursor(commit=True) as cur:
            doc = _past_file(cur, doc_id)
            if not doc:
                return jsonify({"error": "Not found"}), 404
            cur.execute("DELETE FROM past_documents WHERE id=%s", (doc_id,))
        path = os.path.join(config.UPLOAD_FOLDER, str(g.student["id"]), doc["filename"])
        if os.path.exists(path):
            os.remove(path)
        return jsonify({"success": True})
    except Exception as e:
        log_error("documents.delete_past_file", e)
        return jsonify({"error": "Something went wrong on our end. Please try again."}), 500
