"""Students' choices about reminder emails, and the link that turns them off."""
from flask import current_app, url_for
from itsdangerous import BadData, URLSafeSerializer

from ..extensions import db_cursor


def _signer():
    return URLSafeSerializer(current_app.secret_key, salt="email-off")


def footer(student_id):
    link = url_for("misc.email_off", token=_signer().dumps(student_id), _external=True)
    return f"\n\nTo stop these emails: {link}"


def student_from_token(token):
    try:
        return int(_signer().loads(token))
    except (BadData, TypeError, ValueError):
        return None


def set_choices(student_id, reminders, digest):
    with db_cursor(commit=True) as cur:
        cur.execute("UPDATE students SET email_reminders=%s, email_digest=%s WHERE id=%s",
                    (bool(reminders), bool(digest), student_id))
