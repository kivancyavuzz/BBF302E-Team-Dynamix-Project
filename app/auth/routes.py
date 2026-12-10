"""Registration, login and logout (FR-01, FR-02)."""

import re

import psycopg2.errors
from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from ..db import execute, query

bp = Blueprint("auth", __name__)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@bp.before_app_request
def refresh_session_user():
    """Re-read the logged-in user on every request (NFR-02), so a role change or
    a deactivation by the admin takes effect at once, not only at the next login."""
    if "user_id" not in session or request.endpoint == "static":
        return None
    user = query("SELECT full_name, system_role, is_active FROM users WHERE user_id = %s",
                 (session["user_id"],), one=True)
    if user is None or not user["is_active"]:
        session.clear()
        flash("Your account is no longer active. Please contact an admin.", "warning")
        return redirect(url_for("auth.login"))
    session["full_name"] = user["full_name"]
    session["system_role"] = user["system_role"]
    return None


@bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")

        # Server-side validation with field-level messages.
        errors = {}
        if not full_name:
            errors["full_name"] = "Full name is required."
        elif len(full_name) > 100:
            errors["full_name"] = "Full name can be at most 100 characters."
        if not EMAIL_RE.match(email):
            errors["email"] = "Enter a valid e-mail address."
        if len(password) < 8:
            errors["password"] = "Password must be at least 8 characters."
        elif password != confirm:
            errors["confirm"] = "Passwords do not match."

        if not errors:
            try:
                # CREATE (FR-01): only the hash is stored (NFR-01).
                execute(
                    "INSERT INTO users (full_name, email, password_hash) "
                    "VALUES (%s, %s, %s) RETURNING user_id",
                    (full_name, email, generate_password_hash(password)),
                    returning=True,
                )
            except psycopg2.errors.UniqueViolation:
                # The UNIQUE constraint on users.email rejected the row.
                errors["email"] = "This e-mail address is already registered."
            else:
                flash("Account created. You can log in now.", "success")
                return redirect(url_for("auth.login"))

        return render_template("auth/register.html", errors=errors, form=request.form), 400

    return render_template("auth/register.html", errors={}, form={})


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        # READ (FR-02): look the user up by e-mail.
        user = query(
            "SELECT user_id, full_name, password_hash, system_role, is_active "
            "FROM users WHERE email = %s",
            (email,),
            one=True,
        )

        if user is None or not check_password_hash(user["password_hash"], password):
            flash("Wrong e-mail or password.", "danger")
        elif not user["is_active"]:
            flash("This account has been deactivated.", "danger")
        else:
            session.clear()
            session["user_id"] = user["user_id"]
            session["full_name"] = user["full_name"]
            session["system_role"] = user["system_role"]
            flash(f"Welcome, {user['full_name']}!", "success")
            next_url = request.args.get("next", "")
            # Only follow local paths after login.
            if not next_url.startswith("/") or next_url.startswith("//"):
                next_url = url_for("main.index")
            return redirect(next_url)

        return render_template("auth/login.html", email=email), 401

    return render_template("auth/login.html", email="")


@bp.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("main.index"))
