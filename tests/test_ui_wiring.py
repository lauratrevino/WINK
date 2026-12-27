import io



def register(client, email="student@utep.edu"):
    from conftest import mark_email_verified
    resp = client.post("/register", data={
        "email": email, "password": "password123",
        "first_name": "Ada", "last_name": "Lovelace",
        "classification": "Senior", "major": "Computer Science", "university": "University of Texas at El Paso",
        "terms_agree": "on", "research_agree": "on", "age_confirm": "on",
    })
    mark_email_verified(email)
    return resp


class TestNewUIWiring:
    def test_dashboard_renders_conflict_widget_markup(self, client):
        register(client)
        r = client.get("/dashboard")
        assert r.status_code == 200
        assert b"conflict-card" in r.data
        # loadDeadlineConflicts itself now lives in static/js/dashboard.js
        # (extracted out of an inline <script> block) rather than in the
        # page's own HTML — fetch it the same way a browser would and
        # check there instead of assuming it's still inline.
        js = client.get("/static/js/dashboard.js")
        assert js.status_code == 200
        assert b"loadDeadlineConflicts" in js.data

    def test_documents_page_has_doc_type_selector(self, client):
        register(client)
        r = client.get("/documents")
        assert r.status_code == 200
        assert b"doc-type-input" in r.data

    def test_upload_form_doc_type_field_persists_to_real_db(self, client, app):
        from wink.extensions import get_db
        register(client)
        resp = client.post("/upload", data={
            "file": (io.BytesIO(b"1. What is 2+2?"), "quiz.txt"),
            "course": "CS 2302", "crn": "111", "doc_type": "assessment",
        }, content_type="multipart/form-data")
        assert resp.status_code == 200

        with app.app_context():
            conn = get_db(); cur = conn.cursor()
            cur.execute("SELECT doc_type FROM documents WHERE course='CS 2302'")
            row = cur.fetchone()
            cur.close()
        assert row["doc_type"] == "assessment"

    def test_chat_page_has_feedback_buttons_wired(self, client):
        register(client)
        r = client.get("/chat-page")
        assert r.status_code == 200
        # Same as the dashboard conflict-widget case above: these functions
        # now live in static/js/chat.js, not inline in the page HTML.
        js = client.get("/static/js/chat.js")
        assert js.status_code == 200
        assert b"addFeedbackButtons" in js.data
        assert b"winkReport" in js.data
        assert b'id="report-dialog"' in r.data

    def test_practice_page_reflects_real_uploaded_courses(self, client):
        register(client)
        client.post("/upload", data={
            "file": (io.BytesIO(b"syllabus content"), "syllabus.txt"),
            "course": "CS 2302", "crn": "111",
        }, content_type="multipart/form-data")
        r = client.get("/practice-page")
        assert r.status_code == 200
        assert b"CS 2302" in r.data

    def test_profile_update_with_language_reflects_on_dashboard(self, client):
        register(client)
        resp = client.post("/update-profile", json={
            "first_name": "Ada", "last_name": "Lovelace",
            "classification": "Senior", "major": "Computer Science",
            "university": "University of Texas at El Paso", "preferred_language": "Spanish",
        })
        assert resp.status_code == 200
        r = client.get("/dashboard")
        assert b"Spanish" in r.data

    def test_all_pages_still_render_after_ui_additions(self, client):
        register(client)
        for path in ["/dashboard", "/documents", "/chat-page", "/calendar-page", "/practice-page"]:
            r = client.get(path)
            assert r.status_code == 200, f"{path} returned {r.status_code}"
            assert b"/practice-page" in r.data, f"{path} is missing the new nav link"
