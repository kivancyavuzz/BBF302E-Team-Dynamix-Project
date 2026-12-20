"""CSRF protection for every form that changes data (NFR-03).

Each browser session gets one random token, kept in Flask's signed session
cookie. Every POST form sends it back in the hidden field csrf_token (the
templates use {{ csrf_token() }}). A POST whose token is missing or does not
match is refused with HTTP 400 before any view function or SQL runs, so another
web site cannot make a logged-in user's browser submit one of our forms.
"""

import hmac
import secrets

from flask import render_template, request, session

SESSION_KEY = "_csrf_token"
FIELD = "csrf_token"


def csrf_token():
    """The token of the current session, created on first use."""
    token = session.get(SESSION_KEY)
    if not token:
        token = secrets.token_urlsafe(32)
        session[SESSION_KEY] = token
    return token


def check_csrf():
    """Run before every request: refuse a POST without the session's token."""
    if request.method != "POST":
        return None
    expected = session.get(SESSION_KEY, "")
    sent = request.form.get(FIELD, "")
    if expected and sent and hmac.compare_digest(sent, expected):
        return None
    return render_template("auth/csrf_error.html"), 400


def init_app(app):
    # Registered before the blueprints, so it runs before every other
    # before_request function and before any view.
    app.before_request(check_csrf)
    # A Jinja global (not a context processor), so imported macros can use it too.
    app.jinja_env.globals["csrf_token"] = csrf_token
