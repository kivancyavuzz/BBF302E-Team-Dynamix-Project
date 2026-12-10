"""Account module (owner: Kıvanç Yavuz).

FR-03: view and update the profile, change the password, deactivate the own
account. All SQL is in sql.py; the deactivation runs its checks and its
changes in one transaction (db.transaction).
"""

import re

import psycopg2.errors
from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from ..auth.decorators import login_required
from ..db import query, transaction
from . import sql

bp = Blueprint("account", __name__)

PHONE_RE = re.compile(r"^\+?[0-9 ()-]{7,20}$")


class RuleError(Exception):
    """A business rule refused the change; the message is shown to the user."""


def _uid():
    return session["user_id"]


def _blockers():
    """What stops the user from deactivating: open balances and trips where
    the user is the only organizer (Q-09)."""
    params = {"user_id": _uid()}
    return query(sql.OPEN_BALANCES, params), query(sql.SOLE_ORGANIZER_TRIPS, params)


def _render(profile_form=None, profile_errors=None, password_errors=None, status=200):
    profile = query(sql.PROFILE, {"user_id": _uid()}, one=True)
    if profile_form is None:
        profile_form = {"full_name": profile["full_name"], "phone": profile["phone"] or "",
                        "preferred_currency": profile["preferred_currency"]}
    return render_template("account/profile.html", profile=profile,
                           currencies=query(sql.CURRENCIES), form=profile_form,
                           errors=profile_errors or {}, password_errors=password_errors or {}), status


# ---------------------------------------------------------------------------
# FR-03  View and update the profile
# ---------------------------------------------------------------------------
@bp.route("/", methods=["GET", "POST"])
@login_required
def profile():
    if request.method == "GET":
        return _render()

    form = {k: request.form.get(k, "").strip()
            for k in ("full_name", "phone", "preferred_currency")}
    errors = {}
    if not form["full_name"]:
        errors["full_name"] = "Full name is required."
    elif len(form["full_name"]) > 100:
        errors["full_name"] = "Full name can be at most 100 characters."
    if form["phone"] and not PHONE_RE.match(form["phone"]):
        errors["phone"] = "Enter a phone number with 7 to 20 digits, e.g. +90 532 111 22 33."
    if not form["preferred_currency"]:
        errors["preferred_currency"] = "Choose a currency."

    if not errors:
        try:
            with transaction() as cur:
                cur.execute(sql.PROFILE_UPDATE, dict(form, phone=form["phone"] or None,
                                                     user_id=_uid()))
                row = cur.fetchone()
        except psycopg2.errors.ForeignKeyViolation:
            errors["preferred_currency"] = "Unknown currency."
        else:
            if row:
                session["full_name"] = row["full_name"]
            flash("Profile updated.", "success")
            return redirect(url_for("account.profile"))
    return _render(form, errors, status=400)


# ---------------------------------------------------------------------------
# FR-03  Change the password
# ---------------------------------------------------------------------------
@bp.route("/password", methods=["POST"])
@login_required
def change_password():
    current = request.form.get("current_password", "")
    new = request.form.get("new_password", "")
    confirm = request.form.get("confirm_password", "")
    errors = {}
    row = query(sql.PASSWORD_HASH, {"user_id": _uid()}, one=True)
    if row is None or not check_password_hash(row["password_hash"], current):
        errors["current_password"] = "Your current password is not correct."
    if len(new) < 8:
        errors["new_password"] = "The new password must be at least 8 characters."
    elif new != confirm:
        errors["confirm_password"] = "The passwords do not match."
    elif new == current:
        errors["new_password"] = "Choose a password different from the current one."
    if errors:
        return _render(password_errors=errors, status=400)

    with transaction() as cur:
        # Only the salted hash is stored (NFR-01).
        cur.execute(sql.PASSWORD_UPDATE, {"user_id": _uid(),
                                          "password_hash": generate_password_hash(new)})
    flash("Password changed.", "success")
    return redirect(url_for("account.profile"))


# ---------------------------------------------------------------------------
# FR-03  Deactivate the own account (soft delete)
# ---------------------------------------------------------------------------
@bp.route("/deactivate", methods=["GET", "POST"])
@login_required
def deactivate():
    if request.method == "GET":
        balances, sole = _blockers()
        return render_template("account/deactivate.html", balances=balances, sole=sole,
                               error=None)

    password = request.form.get("password", "")
    try:
        with transaction() as cur:
            cur.execute(sql.LOCK_USER, {"user_id": _uid()})
            cur.execute(sql.PASSWORD_HASH, {"user_id": _uid()})
            row = cur.fetchone()
            if row is None or not check_password_hash(row["password_hash"], password):
                raise RuleError("The password is not correct.")
            # The checks run inside the transaction, after the lock, so the
            # answer cannot change between checking and deactivating.
            cur.execute(sql.OPEN_BALANCES, {"user_id": _uid()})
            if cur.fetchall():
                raise RuleError("Settle your open balances first.")
            cur.execute(sql.SOLE_ORGANIZER_TRIPS, {"user_id": _uid()})
            if cur.fetchall():
                raise RuleError("Make another member an organizer of these trips first.")
            cur.execute(sql.DEACTIVATE, {"user_id": _uid()})
            cur.execute(sql.CANCEL_PENDING_INVITATIONS, {"user_id": _uid()})
    except RuleError as e:
        balances, sole = _blockers()
        return render_template("account/deactivate.html", balances=balances, sole=sole,
                               error=str(e)), 400

    session.clear()
    flash("Your account has been deactivated. Your past expenses and payments are kept, "
          "so the balances of your trips do not change.", "info")
    return redirect(url_for("main.index"))
