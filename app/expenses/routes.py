"""Expenses module (owner: Rabia Yıldız).

FR-16 record an expense paid by a member, FR-17 split it between the
participants (equal, exact amounts or percentages), FR-18 list, filter and
open the expenses of a trip, FR-19 the creator or an organizer edits or
deletes an expense, FR-20 reports per category (Q-03), per day with a running
total (Q-04) and the member's own spending per category.
All SQL is in sql.py. The expense, its shares, the check that the shares add
up to the amount (NFR-04) and the notifications run in one transaction.
"""

from datetime import date
from decimal import ROUND_DOWN, Decimal, InvalidOperation

import psycopg2.errors
from flask import (Blueprint, abort, flash, redirect, render_template, request,
                   session, url_for)

from ..auth.decorators import login_required
from ..db import query, transaction
from . import sql

bp = Blueprint("expenses", __name__)

SPLIT_METHODS = {"equal": "Equally", "exact": "Exact amounts", "percentage": "Percentages"}
MAX_AMOUNT = Decimal("9999999999.99")      # NUMERIC(12,2)
CENT = Decimal("0.01")
PAGE_SIZE = 25  # NFR-06: 25 rows per page
PG_INT_MAX = 2_147_483_647                 # PostgreSQL 32-bit INTEGER
MAX_PAGE = 1_000_000                       # safe upper bound for OFFSET


class SplitError(Exception):
    """The shares do not add up to the amount; the transaction is rolled back."""


def _uid():
    return session["user_id"]


def _text(source, key):
    """A form or query value as text. NUL characters cannot be stored in
    PostgreSQL text, so they are dropped instead of failing the request."""
    return source.get(key, "").replace("\x00", "").strip()


def _date(value):
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _int(value):
    """A positive 32-bit PostgreSQL INTEGER, or None."""
    try:
        n = int(value) if value not in (None, "") else None
    except ValueError:
        return None
    if n is None or n < 1 or n > PG_INT_MAX:
        return None
    return n


def _page():
    """Page number from ?page=, clamped so OFFSET never overflows."""
    page = _int(request.args.get("page"))
    return min(page, MAX_PAGE) if page else 1


def _decimal(text):
    """A number typed by the user (comma or dot), or None."""
    try:
        value = Decimal(text.replace("\x00", "").strip().replace(",", "."))
    except (InvalidOperation, AttributeError):
        return None
    return value if value.is_finite() else None


def _two_decimals(value):
    """True if value is in [0, MAX_AMOUNT] and has at most two decimals."""
    if value < 0 or value > MAX_AMOUNT:
        return False
    try:
        return value == value.quantize(CENT)
    except InvalidOperation:
        return False


def load_trip(trip_id):
    """The trip with the user's role; 404 if it does not exist or the user is
    not a member (the same rule as the trips module)."""
    if trip_id < 1 or trip_id > PG_INT_MAX:
        abort(404)
    trip = query(sql.TRIP, {"trip_id": trip_id, "user_id": _uid()}, one=True)
    if trip is None or trip["my_role"] is None:
        abort(404)
    return trip


def load_expense(expense_id):
    """An expense of a trip the user is a member of, else 404."""
    if expense_id < 1 or expense_id > PG_INT_MAX:
        abort(404)
    expense = query(sql.EXPENSE_ONE, {"expense_id": expense_id, "user_id": _uid()}, one=True)
    if expense is None:
        abort(404)
    return expense


# ---------------------------------------------------------------------------
# FR-17  Splitting: the shares are computed in Python with Decimal (never
# float) so that they add up exactly to the amount; only the resulting
# amounts are stored (Milestone 2, Section 10.2).
# ---------------------------------------------------------------------------
def compute_shares(amount, method, participants, values):
    """Return {user_id: share} or raise ValueError with a message.

    participants: user ids in a fixed order (by name). values: the number typed
    next to each participant (an amount for 'exact', a percent for 'percentage').
    """
    n = len(participants)
    if method == "equal":
        # Rounded down to the cent; the cents left over go to the first ones.
        cents = int(amount * 100)
        base, rest = divmod(cents, n)
        return {uid: Decimal(base + (1 if i < rest else 0)) / 100
                for i, uid in enumerate(participants)}

    parsed = {}
    for uid in participants:
        v = _decimal(values.get(uid, ""))
        if v is None or v < 0:
            raise ValueError("Enter a number of 0 or more for every participant.")
        if method == "percentage" and v > 100:
            raise ValueError("Percentages must be between 0 and 100.")
        if v > MAX_AMOUNT:
            raise ValueError("Each share amount is too large.")
        if not _two_decimals(v):
            raise ValueError("Use at most two decimals.")
        parsed[uid] = v.quantize(CENT)

    if method == "exact":
        total = sum(parsed.values())
        if total != amount:
            raise ValueError(f"The amounts add up to {total:.2f}, not {amount:.2f}.")
        return parsed

    # percentage: the percents must add up to 100; the last non-zero participant
    # takes the rounding rest so that the shares add up exactly to the amount.
    total = sum(parsed.values())
    if total != 100:
        raise ValueError(f"The percentages add up to {total:.2f}, not 100.")
    shares = {uid: (amount * p / 100).quantize(CENT, rounding=ROUND_DOWN)
              for uid, p in parsed.items()}
    last = [uid for uid in participants if parsed[uid] > 0][-1]
    shares[last] = amount - (sum(shares.values()) - shares[last])
    return shares


def _read_form(trip, members, categories, currencies, activities):
    keys = ("description", "amount", "currency_code", "expense_date", "category_id",
            "paid_by", "split_method", "activity_id")
    form = {k: _text(request.form, k) for k in keys}
    member_ids = [m["user_id"] for m in members]
    picked = {_int(v) for v in request.form.getlist("participants")}
    form["participants"] = [uid for uid in member_ids if uid in picked]
    form["values"] = {uid: _text(request.form, f"value_{uid}") for uid in member_ids}
    errors = {}

    if not form["description"]:
        errors["description"] = "Describe the expense, e.g. Dinner at the harbour."
    elif len(form["description"]) > 200:
        errors["description"] = "The description can be at most 200 characters."

    amount = _decimal(form["amount"])
    if amount is None:
        errors["amount"] = "Enter an amount, e.g. 250.00."
    elif amount <= 0:
        errors["amount"] = "The amount must be greater than 0."
    elif amount > MAX_AMOUNT:
        errors["amount"] = "The amount is too large."
    elif not _two_decimals(amount):
        errors["amount"] = "Use at most two decimals."
    else:
        amount = amount.quantize(CENT)

    if form["currency_code"] not in {c["currency_code"] for c in currencies}:
        errors["currency_code"] = "Choose a currency."

    expense_date = _date(form["expense_date"])
    if expense_date is None:
        errors["expense_date"] = "Pick the day of the expense."
    elif not trip["start_date"] <= expense_date <= trip["end_date"]:
        errors["expense_date"] = (f"The date must be within the trip "
                                  f"({trip['start_date']:%d %b} – {trip['end_date']:%d %b %Y}).")

    category_id = _int(form["category_id"])
    if category_id not in {c["category_id"] for c in categories}:
        errors["category_id"] = "Choose a category."

    paid_by = _int(form["paid_by"])
    if paid_by not in set(member_ids):
        errors["paid_by"] = "Choose the member who paid."

    activity_id = _int(form["activity_id"])
    if form["activity_id"] and activity_id not in {a["activity_id"] for a in activities}:
        errors["activity_id"] = "Choose an activity of this trip."

    method = form["split_method"]
    shares = None
    if method not in SPLIT_METHODS:
        errors["split_method"] = "Choose how to split the expense."
    elif not form["participants"]:
        errors["participants"] = "Pick at least one participant."
    elif amount is not None and "amount" not in errors:
        try:
            shares = compute_shares(amount, method, form["participants"], form["values"])
        except ValueError as exc:
            errors["participants"] = str(exc)

    values = {"description": form["description"], "amount": amount,
              "currency_code": form["currency_code"], "expense_date": expense_date,
              "category_id": category_id, "paid_by": paid_by, "activity_id": activity_id,
              "split_method": method, "user_id": _uid()}
    return form, errors, values, shares


def _write_shares(cur, expense_id, shares):
    """INSERT the shares and check that they add up to the amount (NFR-04)."""
    cur.execute(sql.SHARES_INSERT, {"expense_id": expense_id,
                                    "user_ids": list(shares.keys()),
                                    "amounts": list(shares.values())})
    if cur.rowcount != len(shares):
        raise SplitError("One of the participants is no longer a member of this trip. "
                         "Nothing was saved.")
    cur.execute(sql.SHARES_CHECK, {"expense_id": expense_id})
    check = cur.fetchone()
    if not check["ok"]:
        # Raising inside transaction() rolls back the expense and its shares.
        raise SplitError(f"The shares add up to {check['shares_total']}, "
                         f"not {check['amount']}. Nothing was saved.")


def _db_error(exc):
    """Turn a constraint error of the database into a message for the form."""
    if isinstance(exc, psycopg2.errors.CheckViolation):
        return "amount", "The database refused the values (the amount must be greater than 0)."
    if isinstance(exc, psycopg2.errors.ForeignKeyViolation):
        return "category_id", "Unknown category, currency, member or activity."
    if isinstance(exc, psycopg2.errors.NumericValueOutOfRange):
        return "amount", "The amount is too large."
    raise exc


def _form_lists(trip, keep_ids=(), keep_category=None):
    return dict(
        members=query(sql.MEMBERS, {"trip_id": trip["trip_id"], "keep_ids": list(keep_ids)}),
        categories=query(sql.CATEGORIES, {"keep_id": keep_category}),
        currencies=query(sql.CURRENCIES, {"base": trip["base_currency"]}),
        activities=query(sql.ACTIVITIES, {"trip_id": trip["trip_id"]}),
    )


# ---------------------------------------------------------------------------
# FR-18  List and filter the expenses of a trip
# ---------------------------------------------------------------------------
@bp.route("/trip/<int:trip_id>")
@login_required
def trip_list(trip_id):
    trip = load_trip(trip_id)
    filters = {
        "category": _int(request.args.get("category")),
        "payer": _int(request.args.get("payer")),
        "member": _int(request.args.get("member")),
        "from": _date(request.args.get("from")),
        "to": _date(request.args.get("to")),
    }
    page = _page()
    rows = query(sql.EXPENSE_LIST, {
        "trip_id": trip_id, "user_id": _uid(),
        "category_id": filters["category"], "payer_id": filters["payer"],
        "member_id": filters["member"],
        "date_from": filters["from"], "date_to": filters["to"],
        "limit": PAGE_SIZE, "offset": (page - 1) * PAGE_SIZE,
    })
    total_rows = rows[0]["total_rows"] if rows else 0
    total_in_base = rows[0]["total_in_base"] if rows else Decimal(0)
    pages = max((total_rows + PAGE_SIZE - 1) // PAGE_SIZE, 1)
    # Keep the filters in the pagination links ('' / None are dropped).
    args = {k: (v.isoformat() if isinstance(v, date) else v)
            for k, v in filters.items() if v is not None}
    return render_template(
        "expenses/index.html", trip=trip, expenses=rows, filters=filters, args=args,
        page=page, pages=pages, total_rows=total_rows, total_in_base=total_in_base,
        members=query(sql.ALL_MEMBERS, {"trip_id": trip_id}),
        categories=query(sql.FILTER_CATEGORIES, {"trip_id": trip_id}),
        split_methods=SPLIT_METHODS,
    )


@bp.route("/<int:expense_id>")
@login_required
def detail(expense_id):
    expense = load_expense(expense_id)
    return render_template("expenses/detail.html", expense=expense,
                           shares=query(sql.SHARES, {"expense_id": expense_id}),
                           split_methods=SPLIT_METHODS)


# ---------------------------------------------------------------------------
# FR-16 / FR-17  Record an expense with its split
# ---------------------------------------------------------------------------
@bp.route("/trip/<int:trip_id>/new", methods=["GET", "POST"])
@login_required
def create(trip_id):
    trip = load_trip(trip_id)
    if trip["status"] != "active":
        flash("This trip is archived: expenses can no longer be recorded.", "warning")
        return redirect(url_for("expenses.trip_list", trip_id=trip_id))
    lists = _form_lists(trip)
    errors = {}
    if request.method == "POST":
        form, errors, values, shares = _read_form(trip, **lists)
        if not errors:
            try:
                # FR-16, FR-17, NFR-04: lock the trip (FOR SHARE) so a concurrent
                # leave/remove/archive waits, then write expense, shares, sum
                # check and participant notifications in one transaction.
                with transaction() as cur:
                    cur.execute(sql.LOCK_TRIP, {"trip_id": trip_id})
                    locked_trip = cur.fetchone()
                    if locked_trip is None or locked_trip["status"] != "active":
                        raise SplitError("The trip is no longer active. Nothing was saved.")
                    if not locked_trip["start_date"] <= values["expense_date"] <= locked_trip["end_date"]:
                        raise SplitError("The trip dates changed; pick a date within the trip.")
                    cur.execute(sql.EXPENSE_INSERT, dict(values, trip_id=trip_id))
                    row = cur.fetchone()
                    if row is None:
                        raise SplitError("The trip, the payer or the category changed in the "
                                         "meantime. Nothing was saved.")
                    _write_shares(cur, row["expense_id"], shares)
                    cur.execute(sql.NOTIFY_ADDED, {"expense_id": row["expense_id"],
                                                   "user_id": _uid()})
            except SplitError as exc:
                errors["participants"] = str(exc)
            except (psycopg2.errors.CheckViolation, psycopg2.errors.ForeignKeyViolation,
                    psycopg2.errors.NumericValueOutOfRange) as exc:
                field, message = _db_error(exc)
                errors[field] = message
            else:
                extra = ""
                if row["currency_code"] != trip["base_currency"]:
                    extra = f" (= {row['amount_in_base']} {trip['base_currency']})"
                flash(f"Expense of {row['amount']} {row['currency_code']}{extra} recorded and "
                      f"split between {len(shares)} participant(s).", "success")
                return redirect(url_for("expenses.detail", expense_id=row["expense_id"]))
        flash("The expense was not saved. Check the form below.", "danger")
    else:
        form = {"description": "", "amount": "", "currency_code": trip["base_currency"],
                "expense_date": min(max(date.today(), trip["start_date"]),
                                    trip["end_date"]).isoformat(),
                "category_id": "", "paid_by": str(_uid()), "split_method": "equal",
                "activity_id": "",
                "participants": [m["user_id"] for m in lists["members"]], "values": {}}
    return render_template("expenses/form.html", trip=trip, expense=None, form=form,
                           errors=errors, split_methods=SPLIT_METHODS,
                           **lists), 400 if errors else 200


# ---------------------------------------------------------------------------
# FR-19  Edit an expense and its split (creator or organizer, active trip)
# ---------------------------------------------------------------------------
@bp.route("/<int:expense_id>/edit", methods=["GET", "POST"])
@login_required
def edit(expense_id):
    expense = load_expense(expense_id)
    if not expense["can_change"]:
        abort(403)
    if expense["trip_status"] != "active":
        flash("This trip is archived: its expenses can no longer be changed.", "warning")
        return redirect(url_for("expenses.detail", expense_id=expense_id))
    trip = {"trip_id": expense["trip_id"], "name": expense["trip_name"],
            "base_currency": expense["base_currency"], "start_date": expense["start_date"],
            "end_date": expense["end_date"], "status": expense["trip_status"]}
    shares = query(sql.SHARES, {"expense_id": expense_id})
    keep = [s["user_id"] for s in shares] + [expense["paid_by"]]
    lists = _form_lists(trip, keep_ids=keep, keep_category=expense["category_id"])
    errors = {}
    if request.method == "POST":
        form, errors, values, new_shares = _read_form(trip, **lists)
        if not errors:
            try:
                with transaction() as cur:
                    # Lock the trip (FOR SHARE) before locking the expense row so
                    # concurrent member removal/leave/archive (FOR UPDATE) waits
                    # and lock order stays trips -> expenses.
                    cur.execute(sql.LOCK_TRIP, {"trip_id": expense["trip_id"]})
                    locked_trip = cur.fetchone()
                    if locked_trip is None or locked_trip["status"] != "active":
                        raise SplitError("The trip is no longer active. Nothing was saved.")
                    if not locked_trip["start_date"] <= values["expense_date"] <= locked_trip["end_date"]:
                        raise SplitError("The trip dates changed; pick a date within the trip.")
                    cur.execute(sql.LOCK_FOR_CHANGE, {"expense_id": expense_id,
                                                      "user_id": _uid()})
                    locked = cur.fetchone()
                    if locked is None:
                        raise SplitError("The expense was deleted or the trip was archived in "
                                         "the meantime. Nothing was saved.")
                    cur.execute(sql.EXPENSE_UPDATE, dict(values, expense_id=expense_id))
                    if cur.fetchone() is None:
                        raise SplitError("The payer or linked activity is no longer valid. "
                                         "Nothing was saved.")
                    # The old split is replaced by the new one and checked again.
                    cur.execute(sql.SHARES_DELETE, {"expense_id": expense_id})
                    _write_shares(cur, expense_id, new_shares)
                    cur.execute(sql.NOTIFY_CHANGED, {
                        "expense_id": expense_id, "user_id": _uid(),
                        "old_participants": locked["old_participants"]})
            except SplitError as exc:
                errors["participants"] = str(exc)
            except (psycopg2.errors.CheckViolation, psycopg2.errors.ForeignKeyViolation,
                    psycopg2.errors.NumericValueOutOfRange) as exc:
                field, message = _db_error(exc)
                errors[field] = message
            else:
                flash("Expense updated. The participants were notified.", "success")
                return redirect(url_for("expenses.detail", expense_id=expense_id))
        flash("The expense was not saved. Check the form below.", "danger")
    else:
        form = {"description": expense["description"], "amount": str(expense["amount"]),
                "currency_code": expense["currency_code"],
                "expense_date": expense["expense_date"].isoformat(),
                "category_id": str(expense["category_id"]),
                "paid_by": str(expense["paid_by"]),
                "split_method": expense["split_method"],
                "activity_id": str(expense["activity_id"] or ""),
                "participants": [s["user_id"] for s in shares],
                "values": _initial_values(expense, shares)}
    return render_template("expenses/form.html", trip=trip, expense=expense, form=form,
                           errors=errors, split_methods=SPLIT_METHODS,
                           **lists), 400 if errors else 200


def _initial_values(expense, shares):
    """The numbers shown next to the participants when the form opens: the
    stored amounts for 'exact', percentages adding up to 100 for 'percentage',
    and empty for 'equal'."""
    if expense["split_method"] == "exact":
        return {s["user_id"]: str(s["share_amount"]) for s in shares}
    if expense["split_method"] == "percentage":
        percents = {s["user_id"]: s["percent"] for s in shares}
        if percents:
            last = list(percents)[-1]
            percents[last] = Decimal(100) - (sum(percents.values()) - percents[last])
        return {uid: str(p) for uid, p in percents.items()}
    return {}


# ---------------------------------------------------------------------------
# FR-19  Delete an expense (creator or organizer, active trip)
# ---------------------------------------------------------------------------
@bp.route("/<int:expense_id>/delete", methods=["POST"])
@login_required
def delete(expense_id):
    expense = load_expense(expense_id)
    if not expense["can_change"]:
        abort(403)
    with transaction() as cur:
        cur.execute(sql.LOCK_TRIP, {"trip_id": expense["trip_id"]})
        cur.execute(sql.EXPENSE_DELETE, {"expense_id": expense_id, "user_id": _uid()})
        row = cur.fetchone()
    if row:
        flash(f"“{row['description']}” deleted; {row['notified']} participant(s) notified.",
              "success")
    else:
        flash("Only expenses of active trips can be deleted.", "warning")
        return redirect(url_for("expenses.detail", expense_id=expense_id))
    return redirect(url_for("expenses.trip_list", trip_id=expense["trip_id"]))


# ---------------------------------------------------------------------------
# FR-20  Reports: Q-03, Q-04 and my spending per category
# ---------------------------------------------------------------------------
@bp.route("/trip/<int:trip_id>/report")
@login_required
def report(trip_id):
    trip = load_trip(trip_id)
    params = {"trip_id": trip_id, "user_id": _uid()}
    return render_template("expenses/report.html", trip=trip,
                           totals=query(sql.REPORT_TOTALS, params, one=True),
                           by_category=query(sql.Q03_BY_CATEGORY, params),
                           by_day=query(sql.Q04_BY_DAY, params),
                           mine=query(sql.MY_BY_CATEGORY, params))


@bp.errorhandler(403)
@bp.errorhandler(404)
def expense_error(error):
    return render_template("expenses/error.html", code=error.code), error.code
