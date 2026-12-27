from types import SimpleNamespace as NS

from wink import config
from wink.extensions import db_cursor
from wink.services import school_profile as sp
from wink.services.system_prompt import build_chat_instructions

PAGE = "https://counseling.sample.edu/crisis"
MAP = "https://www.sample.edu/map"
GOOD = {"crisis_name": "Counseling Center", "crisis_phone": "(555) 123-4567", "crisis_source": PAGE, "map_url": MAP}
STUDENT = {"first_name": "A", "last_name": "B", "classification": "Freshman", "major": "CS"}


def test_only_numbers_from_the_school_site_are_kept():
    kept = sp.clean_help(GOOD, "sample.edu", [PAGE, MAP])
    assert kept["crisis_phone"] == "(555) 123-4567" and kept["map_url"] == MAP
    # Page the search never returned, another site, or a lookalike domain.
    assert sp.clean_help(GOOD, "sample.edu", [])["crisis_phone"] == ""
    for bad in ("https://other.edu/crisis", "https://notsample.edu/crisis", "http://sample.edu/crisis"):
        assert sp.clean_help({**GOOD, "crisis_source": bad}, "sample.edu", [bad])["crisis_phone"] == ""
    assert sp.clean_help({**GOOD, "crisis_phone": "call us"}, "sample.edu", [PAGE])["crisis_phone"] == ""


def test_lookup_saves_and_every_school_gets_a_map(app, monkeypatch):
    results = NS(type="web_search_tool_result", content=[NS(url=PAGE), NS(url=MAP)])
    import json
    reply = NS(content=[results, NS(type="text", text=json.dumps(GOOD))])
    monkeypatch.setattr(sp, "anthropic_client", NS(messages=NS(create=lambda **kw: reply)))
    with app.app_context():
        with db_cursor(commit=True) as cur:
            cur.execute("DELETE FROM school_profiles WHERE university='help college'")
            cur.execute("INSERT INTO school_profiles(university, domain) VALUES('help college','sample.edu')")
        assert sp._claim_help("help college") and not sp._claim_help("help college")
        sp._fetch_help("Help College")
        found = sp.get_help("Help College")
        assert found["crisis_phone"] == "(555) 123-4567" and found["map_url"] == MAP
        unknown = sp.get_help("Brand New College")
        assert unknown["crisis_phone"] == "" and "google.com/maps" in unknown["map_url"]


def test_prompt_gives_the_school_line_and_map():
    text = build_chat_instructions(STUDENT, "2026-12-27", "Sample College", "", school_profile={
        "crisis_name": "Counseling Center", "crisis_phone": "(555) 123-4567", "map_url": MAP})
    assert "988" in text and "(555) 123-4567" in text and f"[Campus map]({MAP})" in text
    plain = build_chat_instructions(STUDENT, "2026-12-27", "Sample College", "")
    assert "988" in plain and "web_search tool right now" in plain


def test_dashboard_shows_campus_help(app, client, monkeypatch):
    from wink.blueprints import dashboard
    monkeypatch.setattr(dashboard, "ensure_profile", lambda name: None)
    with app.app_context(), db_cursor(commit=True) as cur:
        cur.execute("""INSERT INTO students (email, password_hash, first_name, last_name, classification, major,
                       university, email_verified, terms_accepted_at, terms_version) VALUES ('help@x.edu','x','A','B','Freshman','CS',
                       'Adelphi University', TRUE, NOW(), %s) RETURNING id""", (config.TERMS_VERSION,))
        sid = cur.fetchone()["id"]
    with client.session_transaction() as s:
        s["sid"] = sid
    page = client.get("/dashboard").get_data(as_text=True)
    assert "Campus Help" in page and 'href="tel:988"' in page and "Campus map" in page


def test_admin_can_remove_a_wrong_number_for_good(app, client, monkeypatch):
    found = sp.clean_help(GOOD, "sample.edu", [PAGE, MAP])
    monkeypatch.setattr(sp, "lookup_help", lambda name, domain: dict(found))
    with app.app_context(), db_cursor(commit=True) as cur:
        cur.execute("DELETE FROM school_profiles WHERE university='remove college'")
        cur.execute("""INSERT INTO school_profiles(university, domain, crisis_name, crisis_phone, crisis_source)
                       VALUES('remove college','sample.edu','Counseling Center','(555) 123-4567',%s)""", (PAGE,))
        ids = []
        for email, admin in (("boss@x.edu", True), ("kid@x.edu", False)):
            cur.execute("""INSERT INTO students (email, password_hash, first_name, last_name, classification, major,
                           university, university_other_name, email_verified, is_admin, terms_accepted_at, terms_version)
                           VALUES (%s,'x','A','B','Freshman','CS','Other','Remove College',TRUE,%s,NOW(),%s)
                           RETURNING id""", (email, admin, config.TERMS_VERSION))
            ids.append(cur.fetchone()["id"])
    with client.session_transaction() as s:
        s["sid"] = ids[1]
    assert client.get("/admin-schools").status_code != 200
    with client.session_transaction() as s:
        s["sid"] = ids[0]
    monkeypatch.setattr(config, "ADMIN_EMAILS", ("boss@x.edu",), raising=False)
    page = client.get("/admin-schools").get_data(as_text=True)
    assert "Remove College" in page and "(555) 123-4567" in page and "Students: 1" in page
    token = page.split('name="csrf_token" value="')[1].split('"')[0]
    client.post("/admin-schools", data={"school": "Remove College", "csrf_token": token})
    with app.app_context():
        assert sp.get_help("Remove College")["crisis_phone"] == ""
        sp._fetch_help("Remove College")
        assert sp.get_help("Remove College")["crisis_phone"] == ""


def test_chat_instructions_coach_on_graded_work():
    text = build_chat_instructions(STUDENT, "2026-12-27", "Sample College", "")
    assert "ACADEMIC INTEGRITY" in text
    assert "COACH by default" in text
    assert "never refuse" not in text


def test_admin_map_link_is_kept_over_later_lookups(app, monkeypatch):
    pinned = "https://maps.sample.edu/interactive"
    found = sp.clean_help(GOOD, "sample.edu", [PAGE, MAP])
    monkeypatch.setattr(sp, "lookup_help", lambda name, domain: dict(found))
    with app.app_context():
        with db_cursor(commit=True) as cur:
            cur.execute("DELETE FROM school_profiles WHERE university='pin college'")
        assert not sp.set_map("Pin College", "javascript:alert(1)")
        assert sp.set_map("Pin College", pinned)
        sp._fetch_help("Pin College")
        assert sp.get_help("Pin College")["map_url"] == pinned


def test_a_map_file_is_not_accepted():
    pdf = "https://www.sample.edu/campus-map.pdf"
    assert sp.clean_help({**GOOD, "map_url": pdf}, "sample.edu", [PAGE, pdf])["map_url"] == ""


def test_florida_state_gets_its_interactive_map(app):
    with app.app_context():
        with db_cursor(commit=True) as cur:
            cur.execute("DELETE FROM school_profiles WHERE university='florida state university'")
        assert sp.get_help("Florida State University")["map_url"] == "https://map.concept3d.com/?id=1235"


def test_demo_school_shows_a_labeled_sample_map():
    found = sp.get_help("Demo State University")
    assert found["map_sample"] == "UTEP" and found["map_url"] == "https://maps.utep.edu"
