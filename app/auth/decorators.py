"""Access-control decorators for routes (NFR-02).

login_required: unauthenticated users are redirected to the login page.
admin_required: logged-in users without the admin role get HTTP 403.
Trip-level checks (organizer / member) will be added with the trips module.
"""

from functools import wraps

from flask import abort, flash, redirect, request, session, url_for


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in first.", "warning")
            return redirect(url_for("auth.login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if session.get("system_role") != "admin":
            abort(403)
        return view(*args, **kwargs)
    return wrapped
