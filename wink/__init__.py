import logging
import os
import secrets
from datetime import datetime, timedelta
from pathlib import Path

from flask import Flask, g, request, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

from .services.activity import to_local
from . import config, csp_hashes, extensions
from .blueprints import admin, archive, auth, calendar, chat, dashboard, demo, documents, grades, misc, progress, quality, webhooks

logger = logging.getLogger(__name__)


def create_app():
    app = Flask(
        __name__,
        template_folder=os.path.join(config.BASE_DIR, "templates"),
        static_folder=os.path.join(config.BASE_DIR, "static"),
    )
    app.secret_key = config.SECRET_KEY
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=os.environ.get("FLASK_ENV") != "development",
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(days=7),
        MAX_CONTENT_LENGTH=config.MAX_UPLOAD_BYTES,  # None = no limit
    )
    os.makedirs(config.UPLOAD_FOLDER, exist_ok=True)

    trusted_hops = int(os.environ.get("TRUSTED_PROXY_HOPS", "1"))
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=trusted_hops, x_proto=trusted_hops, x_host=trusted_hops)

    extensions.init_app(app)  

    @app.before_request
    def _set_csp_nonce():
        g.csp_nonce = secrets.token_urlsafe(16)

    app.jinja_env.globals["csp_nonce"] = lambda: g.csp_nonce

    def static_url(filename):
        # Appends the file's own last-modified time as a `?v=` query param,
        # so the URL itself changes the moment a CSS/JS file is edited,
        # instead of waiting on the browser's 24h Cache-Control window to
        # notice a static file has changed.
        path = os.path.join(config.BASE_DIR, "static", filename)
        try:
            version = int(os.path.getmtime(path))
        except OSError:
            version = 0
        return f"{url_for('static', filename=filename)}?v={version}"

    app.jinja_env.globals["static_url"] = static_url

    @app.template_filter("local_time")
    def local_time(value, fmt="%b %d, %Y %I:%M %p %Z"):
        """A stored (UTC) time, shown in the viewer's own time zone."""
        if not value:
            return "—"
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        return to_local(value).strftime(fmt)
    app.jinja_env.globals["support_email"] = config.SUPPORT_EMAIL

    @app.context_processor
    def _inject_is_admin():
        # Available in every template as `is_admin` without every blueprint
        # having to pass it in — supports any number of admin accounts
        # (config.ADMIN_EMAILS), not just a single hardcoded address.
        s = getattr(g, "student", None)
        is_admin = bool(s and s.get("email", "").lower() in config.ADMIN_EMAILS)
        return {"is_admin": is_admin}

    _script_hashes, _style_hashes = csp_hashes.compute_hashes(
        Path(config.BASE_DIR) / "templates", Path(config.BASE_DIR) / "static" / "js")
    _script_src_attr = " ".join(f"'sha256-{h}'" for h in _script_hashes)
    _style_src_attr = " ".join(f"'sha256-{h}'" for h in _style_hashes)
    logger.info(
        "CSP: %d event-handler hashes, %d style-attribute hashes computed from templates/ and static/js/",
        len(_script_hashes), len(_style_hashes),
    )

    @app.after_request
    def set_security_headers(response):
        nonce = g.get("csp_nonce", "")
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self'; "
            f"script-src-elem 'self' 'nonce-{nonce}'; "
            f"script-src-attr 'unsafe-hashes' {_script_src_attr}; "
            "style-src 'self'; "
            f"style-src-elem 'self' 'nonce-{nonce}'; "
            f"style-src-attr 'unsafe-hashes' {_style_src_attr}; "
            "img-src 'self' https: data:; "
            "frame-src https://www.google.com; "
            "connect-src 'self' https://en.wikipedia.org; "
            "object-src 'none'; "
            "base-uri 'self'; "
            "frame-ancestors 'self';"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if request.path.startswith("/static/") and response.status_code < 400:
            response.headers["Cache-Control"] = f"public, max-age={config.STATIC_CACHE_MAX_AGE_SECONDS}"
        if os.environ.get("FLASK_ENV") != "development":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    for bp_module in (misc, auth, dashboard, documents, calendar, chat, admin, quality, grades, progress, demo, webhooks, archive):
        app.register_blueprint(bp_module.bp)

    with app.app_context():
        extensions.init_db()
        if os.environ.get("WINK_SAMPLE_DATA") == "1":
            from .services.sample_data import seed_sample_data
            seed_sample_data()

    return app
