"""Admin panel (owner: Kıvanç Yavuz). Only accounts with system_role = 'admin'.

FR-04 statistics (Q-10, Q-11) and user management,
FR-05 currencies, expense categories and activity types.
All SQL is in sql.py; every change runs in one transaction (db.transaction).
"""

import re
from decimal import Decimal, InvalidOperation

import psycopg2.errors
from flask import (Blueprint, abort, flash, redirect, render_template, request,
                   session, url_for)

from ..auth.decorators import admin_required
from ..db import query, transaction
from . import sql

bp = Blueprint("admin", __name__)

PAGE_SIZE = 25  # NFR-06: 25 rows per page
ROLES = ("user", "admin")
CODE_RE = re.compile(r"^[A-Z]{3}$")


def _like(text):
    """User input is matched literally: escape the LIKE wildcards."""
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


# ---------------------------------------------------------------------------
# FR-04  Statistics (Q-10, Q-11)
# ---------------------------------------------------------------------------
@bp.route("/")
@admin_required
def dashboard():
    return render_template("admin/dashboard.html",
                           overview=query(sql.OVERVIEW, one=True),
                           monthly=query(sql.MONTHLY_STATS),
                           top_categories=query(sql.TOP_CATEGORIES),
                           top_types=query(sql.TOP_ACTIVITY_TYPES),
                           unused_accounts=query(sql.UNUSED_ACCOUNTS))


# ---------------------------------------------------------------------------
# FR-04  Users
# ---------------------------------------------------------------------------
@bp.route("/users")
@admin_required
def users():
    q = request.args.get("q", "").strip()
    role = request.args.get("role", "")
    status = request.args.get("status", "")
    if role not in ROLES:
        role = ""
    if status not in ("active", "deactivated"):
        status = ""
    page = max(request.args.get("page", 1, type=int), 1)
    rows = query(sql.USER_SEARCH, {"q": q, "pattern": _like(q), "role": role, "status": status,
                                   "limit": PAGE_SIZE, "offset": (page - 1) * PAGE_SIZE})
    total = rows[0]["total"] if rows else 0
    pages = max((total + PAGE_SIZE - 1) // PAGE_SIZE, 1)
    return render_template("admin/users.html", users=rows, total=total, page=page, pages=pages,
                           filters={"q": q, "role": role, "status": status})


def _load_user(user_id):
    user = query(sql.USER_ONE, {"user_id": user_id}, one=True)
    if user is None:
        abort(404)
    return user


@bp.route("/users/<int:user_id>")
@admin_required
def user_detail(user_id):
    user = _load_user(user_id)
    return render_template("admin/user_detail.html", user=user,
                           trips=query(sql.USER_TRIPS, {"user_id": user_id}),
                           is_me=user_id == session["user_id"])


def _not_on_myself(user_id):
    """An admin cannot change, deactivate or delete their own account here, so
    the panel can never lose its last admin by accident."""
    if user_id == session["user_id"]:
        flash("You cannot change your own account from the admin panel.", "warning")
        return True
    return False


@bp.route("/users/<int:user_id>/role", methods=["POST"])
@admin_required
def change_role(user_id):
    _load_user(user_id)
    if _not_on_myself(user_id):
        return redirect(url_for("admin.user_detail", user_id=user_id))
    role = request.form.get("role", "")
    if role not in ROLES:
        abort(400)
    with transaction() as cur:
        cur.execute(sql.ROLE_UPDATE, {"user_id": user_id, "role": role})
        row = cur.fetchone()
    if row:
        flash(f"{row['full_name']} is now {'an admin' if role == 'admin' else 'a regular user'}.",
              "success")
    return redirect(url_for("admin.user_detail", user_id=user_id))


@bp.route("/users/<int:user_id>/deactivate", methods=["POST"])
@admin_required
def deactivate_user(user_id):
    _load_user(user_id)
    if _not_on_myself(user_id):
        return redirect(url_for("admin.user_detail", user_id=user_id))
    params = {"user_id": user_id}
    promoted, alone = [], []
    with transaction() as cur:
        cur.execute(sql.LOCK_USER, params)
        # FR-04: trips that would be left without an active organizer get the
        # member who joined earliest as their new organizer, in the same transaction.
        cur.execute(sql.SOLE_ORGANIZED_TRIPS, params)
        for trip in cur.fetchall():
            cur.execute(sql.PROMOTE_EARLIEST, {"trip_id": trip["trip_id"], "user_id": user_id})
            new = cur.fetchone()
            if new:
                promoted.append(f"{new['full_name']} ({trip['name']})")
            else:
                alone.append(trip["name"])
        cur.execute(sql.ADMIN_DEACTIVATE, params)
        row = cur.fetchone()
        cur.execute(sql.CANCEL_PENDING_INVITATIONS, params)
    if row is None:
        flash("This account was already deactivated.", "info")
    else:
        msg = f"{row['full_name']} has been deactivated."
        if promoted:
            msg += " New organizers: " + ", ".join(promoted) + "."
        if alone:
            msg += " No other active member in: " + ", ".join(alone) + "."
        flash(msg, "success")
    return redirect(url_for("admin.user_detail", user_id=user_id))


@bp.route("/users/<int:user_id>/reactivate", methods=["POST"])
@admin_required
def reactivate_user(user_id):
    _load_user(user_id)
    with transaction() as cur:
        cur.execute(sql.REACTIVATE, {"user_id": user_id})
        row = cur.fetchone()
    flash(f"{row['full_name']} can log in again." if row else "This account is already active.",
          "success" if row else "info")
    return redirect(url_for("admin.user_detail", user_id=user_id))


@bp.route("/users/<int:user_id>/delete", methods=["POST"])
@admin_required
def delete_user(user_id):
    _load_user(user_id)
    if _not_on_myself(user_id):
        return redirect(url_for("admin.user_detail", user_id=user_id))
    try:
        with transaction() as cur:
            cur.execute(sql.USER_DELETE, {"user_id": user_id})
            row = cur.fetchone()
    except psycopg2.errors.ForeignKeyViolation:
        flash("This account has trip data (memberships, invitations, expenses or payments), "
              "so it cannot be deleted. Deactivate it instead.", "danger")
        return redirect(url_for("admin.user_detail", user_id=user_id))
    flash(f"Account {row['email']} deleted.", "success")
    return redirect(url_for("admin.users"))


# ---------------------------------------------------------------------------
# FR-05  Currencies
# ---------------------------------------------------------------------------
def _read_currency_form(new):
    form = {k: request.form.get(k, "").strip() for k in ("code", "name", "symbol", "rate")}
    form["code"] = form["code"].upper()
    errors = {}
    if new and not CODE_RE.match(form["code"]):
        errors["code"] = "Use the three-letter ISO 4217 code, e.g. AUD."
    if not form["name"]:
        errors["name"] = "Enter the name of the currency."
    elif len(form["name"]) > 50:
        errors["name"] = "The name can be at most 50 characters."
    if not form["symbol"]:
        errors["symbol"] = "Enter the symbol."
    elif len(form["symbol"]) > 5:
        errors["symbol"] = "The symbol can be at most 5 characters."
    try:
        rate = Decimal(form["rate"].replace(",", "."))
        if not rate.is_finite() or rate <= 0:
            raise InvalidOperation
        if rate >= Decimal("1e8"):
            errors["rate"] = "The rate is too large."
    except InvalidOperation:
        rate = None
        errors["rate"] = "Enter a positive number, e.g. 36.4520."
    if form["code"] == "TRY" and rate is not None and rate != 1:
        errors["rate"] = "TRY is the reference currency, its rate is always 1."
    return form, errors, dict(form, rate=rate)


def _render_currencies(form=None, errors=None, status=200):
    return render_template("admin/currencies.html", currencies=query(sql.CURRENCY_LIST),
                           form=form or {}, errors=errors or {}), status


@bp.route("/currencies", methods=["GET", "POST"])
@admin_required
def currencies():
    if request.method == "GET":
        return _render_currencies()
    form, errors, values = _read_currency_form(new=True)
    if not errors:
        try:
            with transaction() as cur:
                cur.execute(sql.CURRENCY_INSERT, values)
        except psycopg2.errors.UniqueViolation as e:
            # The primary key or UNIQUE (name) rejected the row.
            field = "name" if "name" in (e.diag.constraint_name or "") else "code"
            errors[field] = f"A currency with this {field} already exists."
        except psycopg2.errors.CheckViolation:
            errors["rate"] = "The database refused these values."
        else:
            flash(f"{form['code']} · {form['name']} added.", "success")
            return redirect(url_for("admin.currencies"))
    return _render_currencies(form, errors, 400)


@bp.route("/currencies/<code>/edit", methods=["GET", "POST"])
@admin_required
def edit_currency(code):
    currency = query(sql.CURRENCY_ONE, {"code": code}, one=True)
    if currency is None:
        abort(404)
    if request.method == "POST":
        form, errors, values = _read_currency_form(new=False)
        form["code"] = values["code"] = code
        if code == "TRY" and values["rate"] is not None and values["rate"] != 1:
            errors["rate"] = "TRY is the reference currency, its rate is always 1."
        if not errors:
            try:
                with transaction() as cur:
                    cur.execute(sql.CURRENCY_UPDATE, values)
            except psycopg2.errors.UniqueViolation:
                errors["name"] = "Another currency already has this name."
            else:
                flash(f"{code} updated.", "success")
                return redirect(url_for("admin.currencies"))
        return render_template("admin/currency_form.html", currency=currency, form=form,
                               errors=errors), 400
    form = {"code": code, "name": currency["name"], "symbol": currency["symbol"],
            "rate": format(currency["rate_to_try"].normalize(), "f")}
    return render_template("admin/currency_form.html", currency=currency, form=form, errors={})


@bp.route("/currencies/<code>/delete", methods=["POST"])
@admin_required
def delete_currency(code):
    if code == "TRY":
        flash("TRY is the reference currency and cannot be deleted.", "warning")
        return redirect(url_for("admin.currencies"))
    try:
        with transaction() as cur:
            cur.execute(sql.CURRENCY_DELETE, {"code": code})
            row = cur.fetchone()
    except psycopg2.errors.ForeignKeyViolation:
        flash(f"{code} is used by users, trips, reservations, expenses or payments, "
              f"so it cannot be deleted.", "danger")
    else:
        if row:
            flash(f"{code} · {row['name']} deleted.", "success")
    return redirect(url_for("admin.currencies"))


# ---------------------------------------------------------------------------
# FR-05  Expense categories and activity types
# ---------------------------------------------------------------------------
def _kind(kind):
    if kind not in sql.LOOKUPS:
        abort(404)
    return sql.LOOKUPS[kind]


def _read_lookup_form():
    form = {k: request.form.get(k, "").strip() for k in ("name", "description")}
    errors = {}
    if not form["name"]:
        errors["name"] = "Enter a name."
    elif len(form["name"]) > 50:
        errors["name"] = "The name can be at most 50 characters."
    if len(form["description"]) > 255:
        errors["description"] = "The description can be at most 255 characters."
    return form, errors, dict(form, description=form["description"] or None)


@bp.route("/lookups/<kind>", methods=["GET", "POST"])
@admin_required
def lookups(kind):
    info = _kind(kind)
    form, errors, status = {}, {}, 200
    if request.method == "POST":
        form, errors, values = _read_lookup_form()
        if not errors:
            try:
                with transaction() as cur:
                    cur.execute(info["sql"]["insert"], values)
            except psycopg2.errors.UniqueViolation:
                errors["name"] = "This name is already used."
            else:
                flash(f"“{form['name']}” added.", "success")
                return redirect(url_for("admin.lookups", kind=kind))
        status = 400
    return render_template("admin/lookups.html", kind=kind, info=info,
                           rows=query(info["sql"]["list"]), form=form, errors=errors), status


@bp.route("/lookups/<kind>/<int:item_id>/edit", methods=["GET", "POST"])
@admin_required
def edit_lookup(kind, item_id):
    info = _kind(kind)
    item = query(info["sql"]["one"], {"id": item_id}, one=True)
    if item is None:
        abort(404)
    if request.method == "POST":
        form, errors, values = _read_lookup_form()
        if not errors:
            try:
                with transaction() as cur:
                    cur.execute(info["sql"]["update"], dict(values, id=item_id))
            except psycopg2.errors.UniqueViolation:
                errors["name"] = "This name is already used."
            else:
                flash(f"“{form['name']}” updated.", "success")
                return redirect(url_for("admin.lookups", kind=kind))
        return render_template("admin/lookup_form.html", kind=kind, info=info, item=item,
                               form=form, errors=errors), 400
    form = {"name": item["name"], "description": item["description"] or ""}
    return render_template("admin/lookup_form.html", kind=kind, info=info, item=item,
                           form=form, errors={})


@bp.route("/lookups/<kind>/<int:item_id>/active", methods=["POST"])
@admin_required
def toggle_lookup(kind, item_id):
    info = _kind(kind)
    active = request.form.get("active") == "1"
    with transaction() as cur:
        cur.execute(info["sql"]["set_active"], {"id": item_id, "active": active})
        row = cur.fetchone()
    if row:
        flash(f"“{row['name']}” {'activated' if active else 'deactivated'}. "
              + ("It is offered in the forms again." if active
                 else "It is no longer offered in the forms, existing records keep it."),
              "success")
    return redirect(url_for("admin.lookups", kind=kind))


@bp.route("/lookups/<kind>/<int:item_id>/delete", methods=["POST"])
@admin_required
def delete_lookup(kind, item_id):
    info = _kind(kind)
    params = {"id": item_id}
    try:
        with transaction() as cur:
            cur.execute(info["sql"]["delete"], params)
            row = cur.fetchone()
    except psycopg2.errors.ForeignKeyViolation:
        # Used by existing records: the foreign key refused the delete, so the
        # value is deactivated instead (Milestone 2, Section 8).
        with transaction() as cur:
            cur.execute(info["sql"]["set_active"], dict(params, active=False))
            row = cur.fetchone()
        if row:
            flash(f"“{row['name']}” is used by {info['used_by']}, so it was deactivated "
                  f"instead of deleted.", "warning")
    else:
        if row:
            flash(f"“{row['name']}” deleted.", "success")
    return redirect(url_for("admin.lookups", kind=kind))


@bp.errorhandler(404)
def admin_not_found(error):
    return render_template("admin/not_found.html"), 404
