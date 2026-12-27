from datetime import datetime

from wink.services.activity import viewer_zone


def test_times_follow_the_viewers_clock(app):
    show = app.jinja_env.filters["local_time"]
    stored = datetime(2026, 12, 27, 23, 22)  # UTC
    with app.test_request_context(headers={"Cookie": "tz=America/New_York"}):
        assert viewer_zone() == "America/New_York"
        assert show(stored) == "Dec 27, 2026 06:22 PM EST"
    with app.test_request_context(headers={"Cookie": "tz=not-a-zone"}):
        assert show(stored).endswith("MST")
