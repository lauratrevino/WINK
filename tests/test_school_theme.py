from wink.blueprints import misc
from wink.extensions import db_cursor
from wink.services import school_profile as sp
from wink.services.system_prompt import build_chat_instructions


def _student(cur, email, university, other=None):
    cur.execute("""INSERT INTO students (email, password_hash, first_name, last_name, classification, major,
                   university, university_other_name)
                   VALUES (%s,'x','A','B','Freshman','CS',%s,%s) RETURNING id""", (email, university, other))
    return cur.fetchone()["id"]


def test_theme_follows_registered_school(app, client, monkeypatch):
    monkeypatch.setattr(misc, "ensure_profile", lambda name: None)
    with app.app_context(), db_cursor(commit=True) as cur:
        first = _student(cur, "u@x.edu", "Alpha University")
        other = _student(cur, "o@x.edu", "Other", "Sample College")
        cur.execute("""INSERT INTO school_profiles(university, primary_color, accent_color, city, state)
                       VALUES('alpha university','#002855','#FF8200','Alphaville','OH')
                       ON CONFLICT (university) DO NOTHING""")
        cur.execute("""INSERT INTO school_profiles(university, primary_color, accent_color, city, state, domain)
                       VALUES('sample college','#FFCC00','#006633','Springfield','IL','sample.edu')
                       ON CONFLICT (university) DO NOTHING""")
    for sid, expected in ((first, "Alphaville, OH"), (other, "Sample College, Springfield, IL")):
        with client.session_transaction() as s:
            s["sid"] = sid
        css = client.get("/theme.css").get_data(as_text=True)
        assert expected in css
    # A light school color is darkened so white text stays readable.
    assert "--school-primary:#FFCC00" not in css


def test_no_session_keeps_default(client):
    assert client.get("/theme.css").get_data(as_text=True).strip() == ":root{}"


def test_bad_values_never_reach_css():
    p = sp.clean_profile({"primary_color": "red;}", "city": 'X"}{', "domain": "evil.com/x"})
    assert p["primary_color"] == "" and p["domain"] == "" and '"' not in p["city"]


def test_prompt_limits_to_school():
    s = {"first_name": "A", "last_name": "B", "classification": "Freshman", "major": "CS"}
    text = build_chat_instructions(s, "2026-12-26", "Sample College", "",
                                   school_profile={"city": "Springfield", "state": "IL", "domain": "sample.edu"})
    assert "SCHOOL BOUNDARY" in text and "sample.edu" in text
    assert "{university_display}" not in text


def test_signin_registration_and_art_follow_school(app, client, monkeypatch):
    monkeypatch.setattr(misc, "ensure_profile", lambda name: None)
    with app.app_context(), db_cursor(commit=True) as cur:
        cur.execute("""INSERT INTO school_profiles(university, primary_color, accent_color)
                       VALUES('adelphi university','#4B2E83','#2E8B57')
                       ON CONFLICT (university) DO UPDATE SET primary_color='#4B2E83'""")
    original = client.get("/art/avatar").data
    for name in ("avatar", "landing", "register", "documents", "help"):
        response = client.get(f"/art/{name}?school=Adelphi University")
        assert response.status_code == 200 and response.data != client.get(f"/art/{name}").data
    assert client.get("/art/nothing").status_code == 404
    page = client.get("/register?school=Adelphi University")
    assert b"/theme.css?school=Adelphi%20University" in page.data
    # The device remembers the school for the sign-in page.
    assert client.get("/art/avatar").data != original
    assert "#4B2E83" in client.get("/school-theme?school=Adelphi University").get_json()["css"]
    assert client.get("/school-theme?school=Made Up").get_json()["ready"] is False
