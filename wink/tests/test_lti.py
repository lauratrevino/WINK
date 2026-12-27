import time
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from wink import config
from wink.blueprints import lti
from wink.extensions import db_cursor

from test_report_problem import register

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ISS = "https://blackboard.com"
HTTPS = "https://localhost"


@pytest.fixture(autouse=True)
def school(monkeypatch, app):
    monkeypatch.setattr(config, "LTI_DEPLOYMENT_IDS", {"dep-1"})
    monkeypatch.setattr(lti, "_platform_key", lambda token: KEY.public_key())
    with app.app_context(), db_cursor(commit=True) as cur:
        cur.execute("DELETE FROM lti_links")


def start(client):
    r = client.get(f"/lti/login?iss={ISS}&login_hint=abc&client_id={config.LTI_CLIENT_ID}", base_url=HTTPS)
    assert r.status_code == 302 and r.location.startswith(config.LTI_AUTH_URL)
    q = parse_qs(urlparse(r.location).query)
    return q["state"][0], q["nonce"][0]


def token(launch_nonce, **changes):
    now = int(time.time())
    claims = {"iss": ISS, "aud": config.LTI_CLIENT_ID, "sub": "bb-user-1", "exp": now + 300, "iat": now,
              "nonce": launch_nonce, lti.CLAIM + "message_type": "LtiResourceLinkRequest",
              lti.CLAIM + "version": "1.3.0", lti.CLAIM + "deployment_id": "dep-1"}
    claims.update(changes)
    return jwt.encode(claims, KEY, algorithm="RS256")


def launch(client, **changes):
    state, nonce = start(client)
    return client.post("/lti/launch", data={"state": state, "id_token": token(nonce, **changes)}, base_url=HTTPS)


def test_first_visit_connects_then_signs_in(app, client):
    r = launch(client)
    assert r.status_code == 200 and b"/lti/connect" in r.data
    assert b"Create my account" in client.get("/lti/connect", base_url=HTTPS).data
    register(client, "bb@example.edu")
    with client.session_transaction(base_url=HTTPS) as s:
        sid = s["sid"]
        s["lti_pending"] = {"key": [ISS, "dep-1", "bb-user-1"], "at": int(time.time())}
    assert client.get("/dashboard", base_url=HTTPS).location.endswith("/lti/connect")
    assert b"bb@example.edu" in client.get("/lti/connect", base_url=HTTPS).data
    client.post("/lti/connect", data={"choice": "connect"}, base_url=HTTPS)

    other = app.test_client()
    r = launch(other)
    assert b"url=/dashboard" in r.data
    with other.session_transaction(base_url=HTTPS) as s:
        assert s["sid"] == sid


@pytest.mark.parametrize("changes", [
    {"aud": "someone-else"}, {"iss": "https://evil.example"}, {"nonce": "wrong"}, {"exp": 1},
    {lti.CLAIM + "version": "1.1"},
])
def test_bad_tokens_are_refused(client, changes):
    assert launch(client, **changes).status_code == 400


def test_state_works_once_and_needs_its_cookie(app, client):
    state, nonce = start(client)
    data = {"state": state, "id_token": token(nonce)}
    assert app.test_client().post("/lti/launch", data=data, base_url=HTTPS).status_code == 400
    assert client.post("/lti/launch", data=data, base_url=HTTPS).status_code == 200
    client.set_cookie(lti.STATE_COOKIE, state, path="/lti", secure=True)
    assert client.post("/lti/launch", data=data, base_url=HTTPS).status_code == 400


def test_school_that_is_not_turned_on(client):
    r = launch(client, **{lti.CLAIM + "deployment_id": "dep-other"})
    assert r.status_code == 403 and b"dep-other" in r.data


def test_public_key(client):
    key = client.get("/lti/jwks").get_json()["keys"][0]
    assert key["kty"] == "RSA" and "d" not in key
