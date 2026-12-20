"""Payments and balances module (owner: Ömer Faruk Güveloğlu).

FR-21 balances of a trip (Q-01), FR-22 settlement suggestions (Q-02),
FR-23 record a payment to another member; the receiver confirms or rejects it
(only confirmed payments change balances), FR-24 the payer or an organizer
edits or withdraws a pending payment, FR-25 reminders for payments waiting
too long, and the "My money" page with the user's balances in all trips (Q-12).
All SQL is in sql.py; a change and its notification run in one transaction.
"""

from datetime import date
from decimal import Decimal, InvalidOperation

import psycopg2.errors
from flask import (Blueprint, abort, flash, redirect, render_template, request,
                   session, url_for)

from ..auth.decorators import login_required
from ..db import query, transaction
from ..notifications import notify
from . import sql

bp = Blueprint("payments", __name__)

METHODS = {"bank_transfer": "Bank transfer", "cash": "Cash", "card": "Card", "other": "Other"}
STATUSES = ("pending", "confirmed", "rejected")
MAX_AMOUNT = Decimal("9999999999.99")      # NUMERIC(12,2)


def _uid():
    return session["user_id"]


def load_trip(trip_id):
    """The trip with the user's role; 404 if it does not exist or the user is
    not a member (the same rule as the trips module)."""
    trip = query(sql.TRIP, {"trip_id": trip_id, "user_id": _uid()}, one=True)
    if trip is None or trip["my_role"] is None:
        abort(404)
    return trip


def load_payment(payment_id):
    """A payment of which the user is the payer, the receiver or an organizer
    of its trip, else 404."""
    payment = query(sql.PAYMENT_ONE, {"payment_id": payment_id, "user_id": _uid()}, one=True)
    if payment is None:
        abort(404)
    return payment


def _next(default):
    """The page to go back to after a button: only a local path is accepted."""
    target = request.form.get("next", "")
    if target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return default


@bp.app_context_processor
def payments_to_confirm():
    """Number of payments waiting for the user's answer (navigation bar)."""
    if "user_id" not in session:
        return {}
    row = query(sql.TO_CONFIRM_COUNT, {"user_id": session["user_id"]}, one=True)
    return {"payments_to_confirm_count": row["n"] if row else 0}


# ---------------------------------------------------------------------------
# Form reading and validation (FR-23)
# ---------------------------------------------------------------------------
def can_change(payment):
    """FR-24: the payer or an organizer of the trip may edit / withdraw."""
    return payment["payer_id"] == _uid() or payment["i_am_organizer"]


def _amount(value):
    """A form value as a Decimal, or None if it is no usable number."""
    try:
        amount = Decimal(value.strip().replace(",", "."))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and abs(amount.adjusted()) < 20 else None


def _latest_day(trip):
    """The last day a payment can have: today, in the user's city or at the trip
    (it can already be tomorrow in Tokyo)."""
    return max(date.today(), trip["today"])


def _read_form(receivers, currencies, latest_day):
    # PostgreSQL text cannot hold NUL characters: they are dropped, not an error.
    form = {k: request.form.get(k, "").replace("\x00", "").strip()
            for k in ("receiver_id", "amount", "currency_code", "payment_date", "method", "note")}
    errors = {}

    receiver_ids = {r["user_id"] for r in receivers}
    try:
        receiver_id = int(form["receiver_id"])
    except ValueError:
        receiver_id = None
    if receiver_id not in receiver_ids:
        errors["receiver_id"] = "Choose the member you paid."

    amount = _amount(form["amount"])
    if amount is None:
        errors["amount"] = "Enter an amount, e.g. 250.00."
    elif amount <= 0:
        errors["amount"] = "The amount must be greater than 0."
    elif amount > MAX_AMOUNT:
        errors["amount"] = "The amount is too large."
    elif amount != amount.quantize(Decimal("0.01")):
        errors["amount"] = "Use at most two decimals."

    if form["currency_code"] not in {c["currency_code"] for c in currencies}:
        errors["currency_code"] = "Choose a currency."

    try:
        payment_date = date.fromisoformat(form["payment_date"])
    except ValueError:
        payment_date = None
        errors["payment_date"] = "Pick the day you paid."
    else:
        if payment_date > latest_day:
            errors["payment_date"] = "The payment date cannot be in the future."

    if form["method"] not in METHODS:
        errors["method"] = "Choose how you paid."
    if len(form["note"]) > 255:
        errors["note"] = "The note can be at most 255 characters."

    values = {"receiver_id": receiver_id, "amount": amount,
              "currency_code": form["currency_code"], "payment_date": payment_date,
              "method": form["method"], "note": form["note"] or None, "user_id": _uid()}
    return form, errors, values


def _db_error(exc):
    """Turn a constraint error of the database into a message for the form."""
    if isinstance(exc, psycopg2.errors.CheckViolation):
        return "amount", "The database refused the values (amount must be > 0, method must be valid)."
    if isinstance(exc, psycopg2.errors.ForeignKeyViolation):
        return "currency_code", "Unknown currency or member."
    if isinstance(exc, psycopg2.errors.NumericValueOutOfRange):
        return "amount", "The amount is too large."
    raise exc


# ---------------------------------------------------------------------------
# "My money": balances in all trips (Q-12), payments to answer, payments sent
# ---------------------------------------------------------------------------
@bp.route("/")
@login_required
def index():
    # Q-12: balances in all trips, converted to the user's preferred currency.
    balances = query(sql.MY_BALANCES, {"user_id": _uid()})
    currency = query(sql.PREFERRED_CURRENCY, {"user_id": _uid()}, one=True)["preferred_currency"]
    to_confirm = query(sql.TO_CONFIRM, {"user_id": _uid()})
    sent = query(sql.SENT_PENDING, {"user_id": _uid()})
    total = balances[0]["total_pref"] if balances else Decimal(0)
    return render_template("payments/index.html", balances=balances, to_confirm=to_confirm,
                           sent=sent, total=total, currency=currency, methods=METHODS)


# ---------------------------------------------------------------------------
# FR-21 / FR-22  Balances (Q-01), settlement (Q-02) and the payments of one trip
# ---------------------------------------------------------------------------
def _render_trip(trip, form=None, errors=None, status_code=200):
    status = request.args.get("status", "")
    if status not in STATUSES:
        status = ""
    receivers = query(sql.RECEIVERS, {"trip_id": trip["trip_id"], "user_id": _uid()})
    if form is None:
        # A settlement suggestion opens the form already filled in (?to=&amount=).
        form = {"receiver_id": request.args.get("to", ""),
                "amount": request.args.get("amount", ""),
                "currency_code": trip["base_currency"],
                "payment_date": _latest_day(trip).isoformat(),
                "method": "bank_transfer", "note": ""}
    return render_template(
        "payments/trip.html", trip=trip,
        balances=query(sql.BALANCES, {"trip_id": trip["trip_id"]}),
        suggestions=query(sql.SETTLEMENT, {"trip_id": trip["trip_id"]}),
        payments=query(sql.TRIP_PAYMENTS, {"trip_id": trip["trip_id"], "status": status}),
        receivers=receivers,
        currencies=query(sql.CURRENCIES, {"base": trip["base_currency"]}),
        form=form, errors=errors or {}, status=status, statuses=STATUSES, methods=METHODS,
    ), status_code


@bp.route("/trip/<int:trip_id>")
@login_required
def trip(trip_id):
    return _render_trip(load_trip(trip_id))


@bp.route("/trip/<int:trip_id>/new", methods=["POST"])
@login_required
def create(trip_id):
    trip = load_trip(trip_id)
    if trip["status"] != "active":
        flash("This trip is archived: payments can no longer be recorded.", "warning")
        return redirect(url_for("payments.trip", trip_id=trip_id))
    receivers = query(sql.RECEIVERS, {"trip_id": trip_id, "user_id": _uid()})
    currencies = query(sql.CURRENCIES, {"base": trip["base_currency"]})
    form, errors, values = _read_form(receivers, currencies, _latest_day(trip))
    if not errors:
        try:
            # FR-23: the payment and the receiver's notification in one transaction.
            with transaction() as cur:
                cur.execute(sql.LOCK_TRIP, {"trip_id": trip_id})
                cur.execute(sql.PAYMENT_INSERT, dict(values, trip_id=trip_id))
                row = cur.fetchone()
                if row:
                    notify(cur, row["receiver_id"], trip_id, "payment_to_confirm",
                           f"{session['full_name']} says they paid you {row['amount']} "
                           f"{row['currency_code']} in “{trip['name']}”. "
                           f"Please confirm or reject it.")
        except (psycopg2.errors.CheckViolation, psycopg2.errors.ForeignKeyViolation,
                psycopg2.errors.NumericValueOutOfRange) as exc:
            field, message = _db_error(exc)
            errors[field] = message
        else:
            if row is None:
                errors["receiver_id"] = "The receiver is no longer an active member of this trip."
            else:
                extra = ""
                if row["currency_code"] != trip["base_currency"]:
                    extra = f" (= {row['in_base']} {trip['base_currency']})"
                flash(f"Payment of {row['amount']} {row['currency_code']}{extra} recorded. "
                      f"It counts in the balances once the receiver confirms it.", "success")
                return redirect(url_for("payments.trip", trip_id=trip_id) + "#history")
    flash("The payment was not saved. Check the form below.", "danger")
    return _render_trip(trip, form=form, errors=errors, status_code=400)


# ---------------------------------------------------------------------------
# FR-24  Edit / withdraw a pending payment (payer or organizer of the trip)
# ---------------------------------------------------------------------------
@bp.route("/<int:payment_id>/edit", methods=["GET", "POST"])
@login_required
def edit(payment_id):
    payment = load_payment(payment_id)
    if not can_change(payment):
        abort(403)
    if payment["status"] != "pending" or payment["trip_status"] != "active":
        flash("Only pending payments of active trips can be changed.", "warning")
        return redirect(url_for("payments.trip", trip_id=payment["trip_id"]) + "#history")
    # Anybody in the trip except the payer can be the receiver.
    receivers = query(sql.RECEIVERS, {"trip_id": payment["trip_id"],
                                      "user_id": payment["payer_id"]})
    currencies = query(sql.CURRENCIES, {"base": payment["base_currency"]})
    errors = {}
    if request.method == "POST":
        form, errors, values = _read_form(receivers, currencies, _latest_day(payment))
        if not errors:
            try:
                with transaction() as cur:
                    cur.execute(sql.LOCK_TRIP, {"trip_id": payment["trip_id"]})
                    cur.execute(sql.PAYMENT_UPDATE, dict(values, payment_id=payment_id))
                    row = cur.fetchone()
                    if row:
                        notify(cur, row["receiver_id"], row["trip_id"], "payment_to_confirm",
                               f"{session['full_name']} changed a payment to you: "
                               f"{row['amount']} {row['currency_code']} in "
                               f"“{payment['trip_name']}”. Please confirm or reject it.")
                        if row["payer_id"] != _uid():   # an organizer changed it
                            notify(cur, row["payer_id"], row["trip_id"], "payment_status",
                                   f"{session['full_name']} (organizer) changed your payment "
                                   f"to {row['amount']} {row['currency_code']} in "
                                   f"“{payment['trip_name']}”.")
            except (psycopg2.errors.CheckViolation, psycopg2.errors.ForeignKeyViolation,
                    psycopg2.errors.NumericValueOutOfRange) as exc:
                field, message = _db_error(exc)
                errors[field] = message
            else:
                if row is None:
                    flash("The payment was answered or the trip changed in the meantime; "
                          "nothing was saved.", "warning")
                else:
                    flash("Payment updated.", "success")
                return redirect(url_for("payments.trip", trip_id=payment["trip_id"]) + "#history")
    else:
        form = {"receiver_id": str(payment["receiver_id"]), "amount": str(payment["amount"]),
                "currency_code": payment["currency_code"],
                "payment_date": payment["payment_date"].isoformat(),
                "method": payment["method"], "note": payment["note"] or ""}
    if request.method == "POST":
        flash("The payment was not saved. Check the form below.", "danger")
    return render_template("payments/form.html", payment=payment, form=form, errors=errors,
                           receivers=receivers, currencies=currencies,
                           methods=METHODS), 400 if errors else 200


@bp.route("/<int:payment_id>/withdraw", methods=["POST"])
@login_required
def withdraw(payment_id):
    payment = load_payment(payment_id)
    if not can_change(payment):
        abort(403)
    with transaction() as cur:
        cur.execute(sql.LOCK_TRIP, {"trip_id": payment["trip_id"]})
        cur.execute(sql.PAYMENT_DELETE, {"payment_id": payment_id, "user_id": _uid()})
        row = cur.fetchone()
        if row:
            message = (f"{session['full_name']} withdrew the payment of {row['amount']} "
                       f"{row['currency_code']} from {payment['payer']} to "
                       f"{payment['receiver']} in “{payment['trip_name']}”.")
            for to_user in {row["receiver_id"], row["payer_id"]} - {_uid()}:
                notify(cur, to_user, row["trip_id"], "payment_status", message)
    if row:
        flash("Payment withdrawn.", "success")
    else:
        flash("Only pending payments of active trips can be withdrawn.", "warning")
    return redirect(_next(url_for("payments.trip", trip_id=payment["trip_id"]) + "#history"))


# ---------------------------------------------------------------------------
# FR-23  Confirm / reject (receiver only)
# ---------------------------------------------------------------------------
def _respond(payment_id, status):
    payment = load_payment(payment_id)
    if payment["receiver_id"] != _uid():
        abort(403)
    # The amount the receiver saw next to the button (hidden fields of the form).
    seen = {"seen_amount": _amount(request.form.get("seen_amount", "")),
            "seen_currency": request.form.get("seen_currency", "").replace("\x00", "")}
    with transaction() as cur:
        cur.execute(sql.LOCK_TRIP, {"trip_id": payment["trip_id"]})
        cur.execute(sql.RESPOND, dict(seen, payment_id=payment_id, user_id=_uid(),
                                      status=status))
        done = cur.rowcount == 1
    if done and status == "confirmed":
        flash(f"Payment of {payment['amount']} {payment['currency_code']} from "
              f"{payment['payer']} confirmed. The balances are updated.", "success")
    elif done:
        flash(f"Payment from {payment['payer']} rejected. It stays in the history "
              f"but does not change any balance.", "success")
    elif payment["status"] == "pending" and payment["trip_status"] == "active":
        flash(f"{payment['payer']} changed this payment while your page was open. It is now "
              f"{payment['amount']} {payment['currency_code']}: check it and answer again.",
              "warning")
    else:
        flash("This payment was already answered or withdrawn, or the trip is archived.", "info")
    return redirect(_next(url_for("payments.trip", trip_id=payment["trip_id"]) + "#history"))


@bp.route("/<int:payment_id>/confirm", methods=["POST"])
@login_required
def confirm(payment_id):
    return _respond(payment_id, "confirmed")


@bp.route("/<int:payment_id>/reject", methods=["POST"])
@login_required
def reject(payment_id):
    return _respond(payment_id, "rejected")


# FR-25  Reminder for a payment waiting more than 3 days
@bp.route("/<int:payment_id>/remind", methods=["POST"])
@login_required
def remind(payment_id):
    payment = load_payment(payment_id)
    if payment["payer_id"] != _uid():
        abort(403)
    with transaction() as cur:
        cur.execute(sql.REMIND, {"payment_id": payment_id, "user_id": _uid()})
        done = cur.rowcount == 1
    flash(f"{payment['receiver']} was reminded." if done else
          "A reminder can be sent after 3 days, at most once a day.",
          "success" if done else "info")
    return redirect(url_for("payments.index") + "#sent")


@bp.errorhandler(403)
@bp.errorhandler(404)
def payment_error(error):
    return render_template("payments/error.html", code=error.code), error.code
