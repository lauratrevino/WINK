"""Archive and Fresh Start: copy everything to a zip, then erase it.

Tables are discovered from the database, so tables added later are covered
without editing this file.
"""
import csv
import io
import json
import os
import shutil
import zipfile

from psycopg2 import sql

from .. import config
from ..extensions import get_db

# Never written to the archive: passwords, login tokens and keys.
SECRET_COLUMNS = {"password_hash", "verification_token", "token", "share_token",
                  "mfa_secret", "mfa_backup_codes"}
SECRET_TABLES = {"lti_key", "lti_states", "password_resets"}
# Never emptied. students is handled separately so admin logins survive.
KEEP_TABLES = {"students", "lti_key", "alembic_version"}


def _tables(cur):
    cur.execute("SELECT tablename FROM pg_tables WHERE schemaname = current_schema() ORDER BY tablename")
    return [r["tablename"] for r in cur.fetchall()]


def write_archive(target):
    cur = get_db().cursor()
    everything = {}
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for table in _tables(cur):
            if table in SECRET_TABLES:
                continue
            cur.execute(sql.SQL("SELECT * FROM {}").format(sql.Identifier(table)))
            columns = [c[0] for c in cur.description if c[0] not in SECRET_COLUMNS]
            rows = [{c: r[c] for c in columns} for r in cur.fetchall()]
            everything[table] = rows
            out = io.StringIO()
            writer = csv.writer(out)
            writer.writerow(columns)
            for row in rows:
                # A leading quote stops Excel from running a cell as a formula.
                writer.writerow(["'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v
                                 for v in row.values()])
            z.writestr(f"spreadsheets/{table}.csv", "\ufeff" + out.getvalue())
        z.writestr("all_data.json", json.dumps(everything, default=str, indent=1))
        for folder, _, names in os.walk(config.UPLOAD_FOLDER):
            for name in names:
                path = os.path.join(folder, name)
                z.write(path, os.path.join("uploaded_files", os.path.relpath(path, config.UPLOAD_FOLDER)))
    cur.close()


def erase_all():
    """Removes every record and uploaded file except admin logins."""
    uploads = os.path.realpath(config.UPLOAD_FOLDER)
    if os.path.realpath(config.BASE_DIR).startswith(os.path.join(uploads, "")) or uploads == os.path.realpath(config.BASE_DIR):
        raise RuntimeError("UPLOAD_FOLDER contains the app itself. Nothing was erased.")
    admins = list(config.ADMIN_EMAILS)
    conn = get_db()
    cur = conn.cursor()
    try:
        names = [t for t in _tables(cur) if t not in KEEP_TABLES]
        cur.execute(sql.SQL("TRUNCATE {}").format(sql.SQL(", ").join(map(sql.Identifier, names))))
        cur.execute("DELETE FROM students WHERE NOT (LOWER(email) = ANY(%s))", (admins,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
    if os.path.isdir(uploads):
        for entry in os.scandir(uploads):
            if entry.name == "lost+found":
                continue
            if entry.is_dir(follow_symlinks=False):
                shutil.rmtree(entry.path)
            else:
                os.remove(entry.path)
