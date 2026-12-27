"""Blackboard sign-in (LTI 1.3).

Blackboard opens WINK in a new window:
  /lti/login   Blackboard starts the launch; we send it a one-time state.
  /lti/launch  Blackboard posts a signed token; we check it.
  /lti/connect First visit only: the student signs in to (or creates) a WINK
               account and confirms the connection.
  /lti/jwks    WINK's public key, which the developer portal asks for.

WINK stores only the ID Blackboard sends for the student. It never creates or
matches an account from a name or email in the token, so no school can reach
another person's account by claiming their address.
"""
import hmac
import json
import logging
import secrets
import time
from urllib.parse import urlencode

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from flask import g, jsonify, make_response, redirect, render_template, request, session

from .. import config
from ..errors import log_error
from ..extensions import csrf, db_cursor
from ..security import page_login_required, rate_limited
from ..services.analytics import log_event
from .misc import bp

logger = logging.getLogger(__name__)

STATE_COOKIE = "wink_lti_state"
STATE_SECONDS = 600
PENDING_SECONDS = 1800
CLAIM = "https://purl.imsglobal.org/spec/lti/claim/"

_jwks_clients = {}


def _platform_key(token):
    """Blackboard's public key for this token (cached by PyJWKClient)."""
    url = config.LTI_JWKS_URL
    if url not in _jwks_clients:
        _jwks_clients[url] = jwt.PyJWKClient(url, cache_keys=True, timeout=10)
    return _jwks_clients[url].get_signing_key_from_jwt(token).key


def _page(title, message="", status=200, **extra):
    return make_response(render_template("lti.html", title=title, message=message, **extra), status)


def _problem(message="Please go back to Blackboard and open WINK again.", status=400):
    return _page("WINK could not open", message, status)


@bp.route("/lti/login", methods=["GET", "POST"])
@csrf.exempt
def lti_login():
    p = request.values
    if (p.get("iss") not in config.LTI_ISSUERS or not p.get("login_hint")
            or p.get("client_id", config.LTI_CLIENT_ID) != config.LTI_CLIENT_ID):
        return _problem()
    if rate_limited(f"lti:{request.remote_addr}", max_calls=600, window_seconds=60):
        return _problem("Too many tries. Please wait a minute and try again.", 429)
    state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    with db_cursor(commit=True) as cur:
        cur.execute("DELETE FROM lti_states WHERE created_at < NOW() - INTERVAL '10 minutes'")
        cur.execute("INSERT INTO lti_states(state, nonce, issuer) VALUES(%s, %s, %s)", (state, nonce, p["iss"]))
    query = {
        "scope": "openid", "response_type": "id_token", "response_mode": "form_post", "prompt": "none",
        "client_id": config.LTI_CLIENT_ID, "redirect_uri": f"{config.LTI_BASE_URL}/lti/launch",
        "state": state, "nonce": nonce, "login_hint": p["login_hint"],
    }
    if p.get("lti_message_hint"):
        query["lti_message_hint"] = p["lti_message_hint"]
    response = redirect(f"{config.LTI_AUTH_URL}?{urlencode(query)}")
    # SameSite=None: Blackboard posts back from its own site.
    response.set_cookie(STATE_COOKIE, state, max_age=STATE_SECONDS, secure=True, httponly=True,
                        samesite="None", path="/lti")
    return response


def _verified_claims():
    """The token's claims, or None if anything about the launch is wrong."""
    state, token = request.form.get("state", ""), request.form.get("id_token", "")
    cookie = request.cookies.get(STATE_COOKIE, "")
    if not state or not token or not hmac.compare_digest(state.encode(), cookie.encode()):
        return None
    with db_cursor(commit=True) as cur:  # each state works once
        cur.execute("""DELETE FROM lti_states WHERE state=%s AND created_at > NOW() - INTERVAL '10 minutes'
                       RETURNING nonce, issuer""", (state,))
        row = cur.fetchone()
    if not row:
        return None
    try:
        claims = jwt.decode(token, _platform_key(token), algorithms=["RS256"], audience=config.LTI_CLIENT_ID,
                            issuer=row["issuer"], leeway=60,
                            options={"require": ["exp", "iat", "iss", "aud", "sub", "nonce"]})
    except jwt.PyJWTError as e:
        logger.warning("LTI token rejected: %s", e)
        return None
    if (not hmac.compare_digest(str(claims["nonce"]).encode(), row["nonce"].encode())
            or claims.get("azp", config.LTI_CLIENT_ID) != config.LTI_CLIENT_ID
            or claims.get(CLAIM + "message_type") != "LtiResourceLinkRequest"
            or claims.get(CLAIM + "version") != "1.3.0"
            or not claims.get(CLAIM + "deployment_id") or not claims["sub"]):
        return None
    return claims


def _sign_in(student):
    session.clear()
    session.permanent = True
    session["sid"] = student["id"]
    changed = student.get("password_changed_at")
    session["pw_changed_at"] = changed.isoformat() if changed else None


def _linked_student(key):
    """The WINK account joined to this Blackboard user, if it can still be used."""
    with db_cursor(commit=True) as cur:
        cur.execute("""SELECT s.* FROM lti_links l JOIN students s ON s.id = l.student_id
                       WHERE l.issuer=%s AND l.deployment_id=%s AND l.subject=%s""", key)
        student = cur.fetchone()
        if student and (student.get("account_deleted_at") or student.get("anonymized_at")):
            cur.execute("DELETE FROM lti_links WHERE issuer=%s AND deployment_id=%s AND subject=%s", key)
            return None
    return student


@bp.route("/lti/launch", methods=["POST"])
@csrf.exempt
def lti_launch():
    try:
        claims = _verified_claims()
        if not claims:
            return _problem()
        deployment = str(claims[CLAIM + "deployment_id"])
        if deployment not in config.LTI_DEPLOYMENT_IDS:
            logger.warning("LTI launch from a school that is not turned on: deployment %s", deployment)
            return _problem(f"WINK is not turned on for this school yet. Send this code to "
                            f"{config.SUPPORT_EMAIL}: {deployment}", 403)
        key = (claims["iss"], deployment, str(claims["sub"]))
        student = _linked_student(key)
        if student and student.get("is_active") is False:
            return _problem("This account has been suspended. Contact your administrator.", 403)
        if student:
            _sign_in(student)
            log_event(student["id"], "login", {"via": "blackboard"})
            target = "/mfa/verify" if student.get("mfa_enabled") else "/dashboard"
            response = _page("Opening WINK", go=target)
        else:
            session.clear()
            session["lti_pending"] = {"key": list(key), "at": int(time.time())}
            response = _page("Connect Blackboard to WINK", go="/lti/connect")
        response.delete_cookie(STATE_COOKIE, path="/lti", secure=True, httponly=True, samesite="None")
        return response
    except Exception as e:
        log_error("lti.launch", e)
        return _problem("Something went wrong on our end. Please try again.", 500)


def _pending():
    pending = session.get("lti_pending")
    if pending and time.time() - pending["at"] > PENDING_SECONDS:
        session.pop("lti_pending")
        return None
    return pending


@bp.before_app_request
def _finish_connecting():
    # After the student signs in or registers, bring them back to confirm.
    if request.method == "GET" and request.path in ("/dashboard", "/documents") and "sid" in session and _pending():
        return redirect("/lti/connect")


@bp.route("/lti/connect", methods=["GET"])
def lti_connect_page():
    if not _pending():
        return redirect("/dashboard")
    if "sid" not in session:
        return _page("Connect Blackboard to WINK",
                     "Sign in to WINK, or create your account. You only do this once. "
                     "After that, WINK opens from Blackboard without a password.", signed_out=True)
    return _confirm_page()


@page_login_required
def _confirm_page():
    return _page("Connect Blackboard to WINK", f"Connect this Blackboard login to {g.student['email']}?",
                 confirm=True)


@bp.route("/lti/connect", methods=["POST"])
@page_login_required
def lti_connect():
    pending = _pending()
    if not pending:
        return redirect("/dashboard")
    s = g.student
    if request.form.get("choice") != "connect":
        session.pop("lti_pending")
        return redirect("/dashboard")
    if s.get("is_demo") or s["email"].lower() in config.ADMIN_EMAILS:
        session.pop("lti_pending")
        return _problem("Demo and administrator accounts cannot be connected to Blackboard.", 403)
    if s.get("mfa_enabled") and not session.get("mfa_verified"):
        return redirect("/mfa/verify")
    with db_cursor(commit=True) as cur:
        cur.execute("""INSERT INTO lti_links(issuer, deployment_id, subject, student_id) VALUES(%s, %s, %s, %s)
                       ON CONFLICT (issuer, deployment_id, subject) DO UPDATE SET student_id = EXCLUDED.student_id""",
                    (*pending["key"], s["id"]))
    session.pop("lti_pending")
    log_event(s["id"], "blackboard_connected")
    return redirect("/dashboard")


def _tool_key():
    """WINK's own signing key, made once and kept in the database."""
    with db_cursor(commit=True) as cur:
        cur.execute("SELECT private_pem FROM lti_key WHERE id=1")
        row = cur.fetchone()
        if not row:
            pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption()).decode()
            cur.execute("INSERT INTO lti_key(id, private_pem) VALUES(1, %s) ON CONFLICT (id) DO NOTHING", (pem,))
            cur.execute("SELECT private_pem FROM lti_key WHERE id=1")
            row = cur.fetchone()
    return serialization.load_pem_private_key(row["private_pem"].encode(), password=None)


@bp.route("/lti/jwks")
def lti_jwks():
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(_tool_key().public_key()))
    jwk.update({"kid": "wink-lti-1", "use": "sig", "alg": "RS256"})
    return jsonify({"keys": [jwk]})
