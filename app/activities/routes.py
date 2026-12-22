"""Activities, daily plan and reservations module (owner: Furkan Özkan).

FR-11 create, edit and delete activities (creator or organizer), FR-12 going /
maybe / not going with one upsert, FR-13 the day-by-day plan of a trip with
the overlap warning (Q-05), FR-14 reservations (creator or organizer),
FR-15 reservation lists with the ones waiting to become an expense (Q-07) and
turning a reservation into a shared expense. Q-06 lists the most popular
activities. All SQL is in sql.py.

Non-members of a trip get 404, members without the right to change a row get
403, and an archived trip is read-only (the same rules as the trips and
expenses modules).
"""

from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from itertools import groupby

import psycopg2.errors
from flask import (Blueprint, abort, flash, redirect, render_template, request,
                   session, url_for)

from ..auth.decorators import login_required
from ..db import query, transaction
from ..expenses import sql as expense_sql
from ..expenses.routes import compute_shares
from . import sql

bp = Blueprint("activities", __name__)

STATUSES = {"going": "Going", "maybe": "Maybe", "not_going": "Not going"}
WHEN = {"upcoming": "Upcoming", "past": "Past"}
# NFR-06: long lists are shown 25 rows per page.
PAGE_SIZE = 25
RESERVATION_TYPES = {"accommodation": "Accommodation", "flight": "Flight",
                     "transport": "Transport", "restaurant": "Restaurant",
                     "ticket": "Ticket", "other": "Other"}
RESERVATION_STATUSES = {"pending": "Pending", "confirmed": "Confirmed",
                        "cancelled": "Cancelled"}
# Expense category suggested when a reservation becomes an expense (FR-15).
CATEGORY_FOR_TYPE = {"accommodation": "Accommodation", "flight": "Transport",
                     "transport": "Transport", "restaurant": "Food & Drinks",
                     "ticket": "Activities & Tickets", "other": "Other"}
MAX_MONEY = Decimal("9999999999.99")       # NUMERIC(12,2)
CENT = Decimal("0.01")


class ChangeRefused(Exception):
    """The database changed nothing (permission, archived trip, stale page)."""


def _uid():
    return session["user_id"]


# PostgreSQL INTEGER range: an id or a page number outside it cannot match a
# row, and sending it would make the query fail.
INT_MIN, INT_MAX = -2**31, 2**31 - 1


def _int(value):
    """A whole number in the INTEGER range, or None."""
    try:
        number = int(value) if value not in (None, "") else None
    except ValueError:
        return None
    return number if number is None or INT_MIN <= number <= INT_MAX else None


def _count(n, word, one=None):
    """“1 answer”, “3 answers” for the messages; with one="the": “the answer”."""
    if n == 1 and one:
        return f"{one} {word}"
    return f"{n} {word}{'' if n == 1 else 's'}"


def _page():
    """Page number from ?page=, at least 1."""
    page = _int(request.args.get("page"))
    return page if page and page > 0 else 1


def _pages(rows):
    """Number of pages for a list whose rows carry COUNT(*) OVER () as total_rows."""
    total = rows[0]["total_rows"] if rows else 0
    return total, max((total + PAGE_SIZE - 1) // PAGE_SIZE, 1)


def _args(filters):
    """Filters to keep in the page links; empty ones are dropped."""
    return {k: (v.isoformat() if isinstance(v, date) else v)
            for k, v in filters.items() if v is not None}


def _date(value):
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _time(value):
    try:
        return time.fromisoformat(value) if value else None
    except ValueError:
        return None


def _datetime(value):
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def _money(text):
    """A non-negative amount with at most two decimals, or an error message."""
    try:
        value = Decimal(text.strip().replace(",", "."))
    except (InvalidOperation, AttributeError):
        return None, "Enter a number, e.g. 25.00."
    if not value.is_finite() or value < 0:
        return None, "The amount must be 0 or more."
    # Checked before quantize(): 1e50 would overflow the decimal context.
    if value > MAX_MONEY:
        return None, "The amount is too large."
    if value != value.quantize(CENT):
        return None, "Use at most two decimals."
    return value, None


def load_trip(trip_id):
    """The trip with the user's role; 404 if missing or the user is not a member."""
    trip = query(sql.TRIP, {"trip_id": trip_id, "user_id": _uid()}, one=True)
    if trip is None or trip["my_role"] is None:
        abort(404)
    return trip


def load_activity(activity_id):
    activity = query(sql.ACTIVITY_ONE, {"activity_id": activity_id, "user_id": _uid()}, one=True)
    if activity is None:
        abort(404)
    return activity


def load_reservation(reservation_id):
    reservation = query(sql.RESERVATION_ONE,
                        {"reservation_id": reservation_id, "user_id": _uid()}, one=True)
    if reservation is None:
        abort(404)
    return reservation


def _trip_of(row):
    """The trip fields the forms need, taken from an activity / reservation row."""
    return {"trip_id": row["trip_id"], "name": row["trip_name"], "status": row["trip_status"],
            "start_date": row["start_date"], "end_date": row["end_date"],
            "base_currency": row["base_currency"]}


# ===========================================================================
# FR-11 / FR-12  Activities of a trip
# ===========================================================================
@bp.route("/trip/<int:trip_id>")
@login_required
def trip_list(trip_id):
    trip = load_trip(trip_id)
    filters = {"type": _int(request.args.get("type")), "day": _date(request.args.get("day"))}
    page = _page()
    rows = query(sql.ACTIVITY_LIST, {"trip_id": trip_id, "user_id": _uid(),
                                     "type_id": filters["type"], "day": filters["day"],
                                     "limit": PAGE_SIZE, "offset": (page - 1) * PAGE_SIZE})
    total, pages = _pages(rows)
    if page > pages:
        return redirect(url_for("activities.trip_list", trip_id=trip_id, **_args(filters)))
    organizer = trip["my_role"] == "organizer"
    for r in rows:
        r["can_change"] = r["created_by"] == _uid() or organizer
    days = [(d, list(items)) for d, items in groupby(rows, key=lambda r: r["activity_date"])]
    return render_template("activities/index.html", trip=trip, days=days, total=total,
                           page=page, pages=pages, args=_args(filters),
                           filters=filters, statuses=STATUSES,
                           types=query(sql.TRIP_TYPES, {"trip_id": trip_id}),
                           popular=query(sql.Q06_POPULAR, {"trip_id": trip_id}))


@bp.route("/<int:activity_id>")
@login_required
def detail(activity_id):
    activity = load_activity(activity_id)
    participants = query(sql.PARTICIPANTS, {"activity_id": activity_id})
    counts = {s: sum(1 for p in participants if p["status"] == s) for s in STATUSES}
    me = next((p for p in participants if p["user_id"] == _uid()), None)
    return render_template("activities/detail.html", activity=activity,
                           participants=participants, counts=counts, statuses=STATUSES,
                           my_status=me["status"] if me else None,
                           reservations=query(sql.LINKED_RESERVATIONS, {"activity_id": activity_id}),
                           expenses=query(sql.LINKED_EXPENSES, {"activity_id": activity_id}),
                           reservation_types=RESERVATION_TYPES,
                           reservation_statuses=RESERVATION_STATUSES)


def _read_activity_form(trip, types):
    keys = ("title", "type_id", "activity_date", "start_time", "end_time",
            "location", "est_cost", "notes")
    # A NUL character cannot be stored in PostgreSQL text; it is dropped, as in
    # the trips and payments forms.
    form = {k: request.form.get(k, "").replace("\x00", "").strip() for k in keys}
    errors = {}

    if not form["title"]:
        errors["title"] = "Give the activity a title, e.g. Museum visit."
    elif len(form["title"]) > 150:
        errors["title"] = "The title can be at most 150 characters."

    type_id = _int(form["type_id"])
    if type_id not in {t["activity_type_id"] for t in types}:
        errors["type_id"] = "Choose an activity type."

    day = _date(form["activity_date"])
    if day is None:
        errors["activity_date"] = "Pick the day of the activity."
    elif not trip["start_date"] <= day <= trip["end_date"]:
        errors["activity_date"] = (f"The day must be within the trip "
                                   f"({trip['start_date']:%d %b} – {trip['end_date']:%d %b %Y}).")

    start, end = _time(form["start_time"]), _time(form["end_time"])
    if form["start_time"] and start is None:
        errors["start_time"] = "Enter a time such as 09:30."
    if form["end_time"] and end is None:
        errors["end_time"] = "Enter a time such as 12:00."
    if start and end and end <= start:
        # Same rule as CHECK (end_time > start_time) in the schema.
        errors["end_time"] = "The end time must be after the start time."

    if len(form["location"]) > 200:
        errors["location"] = "The location can be at most 200 characters."

    est_cost = None
    if form["est_cost"]:
        est_cost, message = _money(form["est_cost"])
        if message:
            errors["est_cost"] = message

    values = {"title": form["title"], "type_id": type_id, "activity_date": day,
              "start_time": start, "end_time": end, "location": form["location"] or None,
              "est_cost": est_cost, "notes": form["notes"] or None, "user_id": _uid()}
    return form, errors, values


def _activity_db_error(exc):
    if isinstance(exc, psycopg2.errors.CheckViolation):
        return "end_time", "The database refused the values (end time after start time, cost of 0 or more)."
    if isinstance(exc, psycopg2.errors.ForeignKeyViolation):
        return "type_id", "Unknown activity type."
    raise exc


@bp.route("/trip/<int:trip_id>/new", methods=["GET", "POST"])
@login_required
def create(trip_id):
    trip = load_trip(trip_id)
    if trip["status"] != "active":
        flash("This trip is archived: activities can no longer be added.", "warning")
        return redirect(url_for("activities.trip_list", trip_id=trip_id))
    types = query(sql.ACTIVITY_TYPES, {"keep_id": None})
    errors = {}
    if request.method == "POST":
        form, errors, values = _read_activity_form(trip, types)
        if not errors:
            try:
                # FR-11 + FR-12: the activity and the creator's "going" together.
                with transaction() as cur:
                    cur.execute(sql.ACTIVITY_INSERT, dict(values, trip_id=trip_id))
                    row = cur.fetchone()
                    if row is None:
                        raise ChangeRefused
                    cur.execute(sql.CREATOR_GOING, {"activity_id": row["activity_id"],
                                                    "user_id": _uid()})
            except ChangeRefused:
                errors["title"] = "The trip or the activity type changed in the meantime. Nothing was saved."
            except (psycopg2.errors.CheckViolation, psycopg2.errors.ForeignKeyViolation) as exc:
                field, message = _activity_db_error(exc)
                errors[field] = message
            else:
                flash(f"“{row['title']}” added. You are marked as going.", "success")
                return redirect(url_for("activities.detail", activity_id=row["activity_id"]))
        flash("The activity was not saved. Check the form below.", "danger")
    else:
        day = request.args.get("day") or min(max(date.today(), trip["start_date"]),
                                              trip["end_date"]).isoformat()
        form = {"title": "", "type_id": "", "activity_date": day, "start_time": "",
                "end_time": "", "location": "", "est_cost": "", "notes": ""}
    return render_template("activities/form.html", trip=trip, activity=None, form=form,
                           errors=errors, types=types), 400 if errors else 200


@bp.route("/<int:activity_id>/edit", methods=["GET", "POST"])
@login_required
def edit(activity_id):
    activity = load_activity(activity_id)
    if not activity["can_change"]:
        abort(403)
    trip = _trip_of(activity)
    if trip["status"] != "active":
        flash("This trip is archived: its activities can no longer be changed.", "warning")
        return redirect(url_for("activities.detail", activity_id=activity_id))
    types = query(sql.ACTIVITY_TYPES, {"keep_id": activity["activity_type_id"]})
    errors = {}
    if request.method == "POST":
        form, errors, values = _read_activity_form(trip, types)
        if not errors:
            try:
                with transaction() as cur:
                    cur.execute(sql.ACTIVITY_UPDATE, dict(values, activity_id=activity_id))
                    if cur.fetchone() is None:
                        raise ChangeRefused
            except ChangeRefused:
                errors["title"] = ("The activity was deleted, the trip was archived or your "
                                   "role changed in the meantime. Nothing was saved.")
            except (psycopg2.errors.CheckViolation, psycopg2.errors.ForeignKeyViolation) as exc:
                field, message = _activity_db_error(exc)
                errors[field] = message
            else:
                flash("Activity updated.", "success")
                return redirect(url_for("activities.detail", activity_id=activity_id))
        flash("The activity was not saved. Check the form below.", "danger")
    else:
        form = {"title": activity["title"], "type_id": str(activity["activity_type_id"]),
                "activity_date": activity["activity_date"].isoformat(),
                "start_time": activity["start_time"].strftime("%H:%M") if activity["start_time"] else "",
                "end_time": activity["end_time"].strftime("%H:%M") if activity["end_time"] else "",
                "location": activity["location"] or "",
                "est_cost": str(activity["est_cost_per_person"]) if activity["est_cost_per_person"] is not None else "",
                "notes": activity["notes"] or ""}
    return render_template("activities/form.html", trip=trip, activity=activity, form=form,
                           errors=errors, types=types), 400 if errors else 200


@bp.route("/<int:activity_id>/delete", methods=["POST"])
@login_required
def delete(activity_id):
    activity = load_activity(activity_id)
    if not activity["can_change"]:
        abort(403)
    params = {"activity_id": activity_id, "user_id": _uid()}
    # FR-11: lock, notify the members who said going / maybe, then delete.
    # Participations cascade; linked reservations and expenses are kept (SET NULL).
    with transaction() as cur:
        cur.execute(sql.ACTIVITY_LOCK, params)
        locked = cur.fetchone()
        if locked is not None:
            cur.execute(sql.NOTIFY_ACTIVITY_DELETED, params)
            notified = cur.rowcount
            cur.execute(sql.ACTIVITY_DELETE, params)
    if locked is None:
        flash("Only activities of active trips can be deleted.", "warning")
        return redirect(url_for("activities.detail", activity_id=activity_id))
    kept = []
    if locked["reservations"]:
        kept.append(_count(locked["reservations"], "linked reservation", "the"))
    if locked["expenses"]:
        kept.append(_count(locked["expenses"], "linked expense", "the"))
    linked = locked["reservations"] + locked["expenses"]
    extra = f" {' and '.join(kept)} {'was' if linked == 1 else 'were'} kept." if kept else ""
    extra = extra[:2].upper() + extra[2:]
    answers = locked["answers"]
    removed = (f" Its {_count(answers, 'answer')} {'was' if answers == 1 else 'were'} removed."
               if answers else "")
    told = f" {_count(notified, 'member')} {'was' if notified == 1 else 'were'} notified." if notified else ""
    flash(f"“{locked['title']}” was deleted.{removed}{told}{extra}", "success")
    return redirect(url_for("activities.trip_list", trip_id=locked["trip_id"]))


@bp.route("/<int:activity_id>/participation", methods=["POST"])
@login_required
def participation(activity_id):
    activity = load_activity(activity_id)
    status = request.form.get("status", "")
    params = {"activity_id": activity_id, "user_id": _uid(), "status": status}
    if status == "clear":
        with transaction() as cur:
            cur.execute(sql.PARTICIPATION_DELETE, params)
            changed = cur.fetchone() is not None
        message = "Your answer was removed."
    elif status in STATUSES:
        # FR-12: one upsert adds the answer or changes it.
        with transaction() as cur:
            cur.execute(sql.PARTICIPATION_UPSERT, params)
            changed = cur.fetchone() is not None
        message = f"You are marked as “{STATUSES[status]}” for “{activity['title']}”."
    else:
        abort(400)
    if changed:
        flash(message, "success")
    else:
        flash("This trip is archived: answers can no longer be changed.", "warning")
    target = request.form.get("next")
    if target not in ("list", "plan"):
        return redirect(url_for("activities.detail", activity_id=activity_id))
    endpoint = "activities.trip_list" if target == "list" else "activities.plan"
    return redirect(url_for(endpoint, trip_id=activity["trip_id"]) + f"#activity-{activity_id}")


# ===========================================================================
# FR-13  Day-by-day plan with the overlap warning (Q-05)
# ===========================================================================
@bp.route("/trip/<int:trip_id>/plan")
@login_required
def plan(trip_id):
    trip = load_trip(trip_id)
    params = {"trip_id": trip_id, "user_id": _uid()}
    items = query(sql.ITINERARY, params)
    overlaps = query(sql.Q05_OVERLAPS, params)
    clashing = {o["id_1"] for o in overlaps} | {o["id_2"] for o in overlaps}
    days = [(d, list(rows)) for d, rows in groupby(items, key=lambda r: r["item_date"])]
    return render_template("activities/plan.html", trip=trip, days=days, overlaps=overlaps,
                           clashing=clashing, statuses=STATUSES,
                           today=trip["now_local"].date())


# ===========================================================================
# FR-14 / FR-15  Reservations
# ===========================================================================
@bp.route("/trip/<int:trip_id>/reservations")
@login_required
def reservations(trip_id):
    trip = load_trip(trip_id)
    filters = {"type": request.args.get("type") or None,
               "status": request.args.get("status") or None,
               "when": request.args.get("when") or None}
    if filters["type"] not in RESERVATION_TYPES:
        filters["type"] = None
    if filters["status"] not in RESERVATION_STATUSES:
        filters["status"] = None
    if filters["when"] not in WHEN:
        filters["when"] = None
    params = {"trip_id": trip_id, "rtype": filters["type"], "status": filters["status"],
              "when": filters["when"]}
    page = _page()
    rows = query(sql.RESERVATION_LIST, {**params, "limit": PAGE_SIZE,
                                        "offset": (page - 1) * PAGE_SIZE})
    total, pages = _pages(rows)
    if page > pages:
        return redirect(url_for("activities.reservations", trip_id=trip_id, **_args(filters)))
    organizer = trip["my_role"] == "organizer"
    for r in rows:
        r["can_change"] = r["created_by"] == _uid() or organizer
    totals = {t["currency_code"]: t["total"] for t in query(sql.RESERVATION_TOTALS, params)}
    return render_template("activities/reservations.html", trip=trip, reservations=rows,
                           filters=filters, totals=totals, total=total, when=WHEN,
                           page=page, pages=pages, args=_args(filters),
                           waiting=query(sql.Q07_UNCONVERTED, {"trip_id": trip_id}),
                           reservation_types=RESERVATION_TYPES,
                           reservation_statuses=RESERVATION_STATUSES)


def _read_reservation_form(trip, activities, currencies):
    keys = ("reservation_type", "provider", "confirmation_code", "start_datetime",
            "end_datetime", "address", "cost", "currency_code", "status", "activity_id")
    # A NUL character cannot be stored in PostgreSQL text; it is dropped, as in
    # the trips and payments forms.
    form = {k: request.form.get(k, "").replace("\x00", "").strip() for k in keys}
    errors = {}

    if form["reservation_type"] not in RESERVATION_TYPES:
        errors["reservation_type"] = "Choose the type of the reservation."
    if not form["provider"]:
        errors["provider"] = "Who is the booking with? e.g. Hotel Centrale, Pegasus."
    elif len(form["provider"]) > 100:
        errors["provider"] = "The provider can be at most 100 characters."
    if len(form["confirmation_code"]) > 50:
        errors["confirmation_code"] = "The confirmation code can be at most 50 characters."

    start, end = _datetime(form["start_datetime"]), _datetime(form["end_datetime"])
    if start is None:
        errors["start_datetime"] = "Pick the start date and time."
    elif not trip["start_date"] <= start.date() <= trip["end_date"]:
        errors["start_datetime"] = (f"The start must be within the trip "
                                    f"({trip['start_date']:%d %b} – {trip['end_date']:%d %b %Y}).")
    if form["end_datetime"] and end is None:
        errors["end_datetime"] = "Pick a valid end date and time."
    elif start and end and end < start:
        # Same rule as CHECK (end_datetime >= start_datetime) in the schema.
        errors["end_datetime"] = "The end cannot be before the start."

    if len(form["address"]) > 255:
        errors["address"] = "The address can be at most 255 characters."

    cost, message = _money(form["cost"] or "0")
    if message:
        errors["cost"] = message
    if form["currency_code"] not in {c["currency_code"] for c in currencies}:
        errors["currency_code"] = "Choose a currency."
    if form["status"] not in RESERVATION_STATUSES:
        errors["status"] = "Choose a status."

    activity_id = _int(form["activity_id"])
    if form["activity_id"] and activity_id not in {a["activity_id"] for a in activities}:
        errors["activity_id"] = "Choose an activity of this trip."

    values = {"rtype": form["reservation_type"], "provider": form["provider"],
              "confirmation_code": form["confirmation_code"] or None,
              "start_datetime": start, "end_datetime": end,
              "address": form["address"] or None, "cost": cost,
              "currency_code": form["currency_code"], "status": form["status"],
              "activity_id": activity_id, "user_id": _uid()}
    return form, errors, values


def _reservation_db_error(exc):
    if isinstance(exc, psycopg2.errors.CheckViolation):
        return "end_datetime", "The database refused the values (end after start, cost of 0 or more)."
    if isinstance(exc, psycopg2.errors.ForeignKeyViolation):
        return "currency_code", "Unknown currency or activity."
    raise exc


def _reservation_lists(trip):
    return {"activities": query(sql.TRIP_ACTIVITIES, {"trip_id": trip["trip_id"]}),
            "currencies": query(sql.CURRENCIES, {"base": trip["base_currency"]})}


@bp.route("/trip/<int:trip_id>/reservations/new", methods=["GET", "POST"])
@login_required
def create_reservation(trip_id):
    trip = load_trip(trip_id)
    if trip["status"] != "active":
        flash("This trip is archived: reservations can no longer be added.", "warning")
        return redirect(url_for("activities.reservations", trip_id=trip_id))
    lists = _reservation_lists(trip)
    errors = {}
    if request.method == "POST":
        form, errors, values = _read_reservation_form(trip, **lists)
        if not errors:
            try:
                with transaction() as cur:
                    cur.execute(sql.RESERVATION_INSERT, dict(values, trip_id=trip_id))
                    row = cur.fetchone()
                    if row is None:
                        raise ChangeRefused
            except ChangeRefused:
                errors["provider"] = "The trip or the activity changed in the meantime. Nothing was saved."
            except (psycopg2.errors.CheckViolation, psycopg2.errors.ForeignKeyViolation) as exc:
                field, message = _reservation_db_error(exc)
                errors[field] = message
            else:
                flash(f"Reservation with {row['provider']} saved.", "success")
                return redirect(url_for("activities.reservations", trip_id=trip_id))
        flash("The reservation was not saved. Check the form below.", "danger")
    else:
        activity = query(sql.ACTIVITY_ONE, {"activity_id": _int(request.args.get("activity")),
                                            "user_id": _uid()}, one=True)
        linked = activity if activity and activity["trip_id"] == trip_id else None
        start = ""
        if linked:
            start = f"{linked['activity_date']}T{(linked['start_time'] or time(9)).strftime('%H:%M')}"
        form = {"reservation_type": "ticket" if linked else "", "provider": "",
                "confirmation_code": "", "start_datetime": start, "end_datetime": "",
                "address": (linked["location"] or "") if linked else "", "cost": "",
                "currency_code": trip["base_currency"], "status": "pending",
                "activity_id": str(linked["activity_id"]) if linked else ""}
    return render_template("activities/reservation_form.html", trip=trip, reservation=None,
                           form=form, errors=errors, reservation_types=RESERVATION_TYPES,
                           reservation_statuses=RESERVATION_STATUSES,
                           **lists), 400 if errors else 200


@bp.route("/reservations/<int:reservation_id>/edit", methods=["GET", "POST"])
@login_required
def edit_reservation(reservation_id):
    reservation = load_reservation(reservation_id)
    if not reservation["can_change"]:
        abort(403)
    trip = _trip_of(reservation)
    if trip["status"] != "active":
        flash("This trip is archived: its reservations can no longer be changed.", "warning")
        return redirect(url_for("activities.reservations", trip_id=trip["trip_id"]))
    lists = _reservation_lists(trip)
    errors = {}
    if request.method == "POST":
        form, errors, values = _read_reservation_form(trip, **lists)
        if not errors:
            try:
                with transaction() as cur:
                    cur.execute(sql.RESERVATION_UPDATE, dict(values, reservation_id=reservation_id))
                    row = cur.fetchone()
                    if row is None:
                        raise ChangeRefused
                    if row["status"] != reservation["status"]:
                        cur.execute(sql.NOTIFY_RESERVATION_STATUS,
                                    {"reservation_id": reservation_id, "user_id": _uid()})
            except ChangeRefused:
                errors["provider"] = ("The reservation was deleted, the trip was archived or your "
                                      "role changed in the meantime. Nothing was saved.")
            except (psycopg2.errors.CheckViolation, psycopg2.errors.ForeignKeyViolation) as exc:
                field, message = _reservation_db_error(exc)
                errors[field] = message
            else:
                extra = " The other members were notified of the new status." \
                    if row["status"] != reservation["status"] else ""
                flash(f"Reservation with {row['provider']} updated.{extra}", "success")
                return redirect(url_for("activities.reservations", trip_id=trip["trip_id"]))
        flash("The reservation was not saved. Check the form below.", "danger")
    else:
        fmt = "%Y-%m-%dT%H:%M"
        form = {"reservation_type": reservation["reservation_type"],
                "provider": reservation["provider"],
                "confirmation_code": reservation["confirmation_code"] or "",
                "start_datetime": reservation["start_datetime"].strftime(fmt),
                "end_datetime": reservation["end_datetime"].strftime(fmt) if reservation["end_datetime"] else "",
                "address": reservation["address"] or "", "cost": str(reservation["cost"]),
                "currency_code": reservation["currency_code"], "status": reservation["status"],
                "activity_id": str(reservation["activity_id"] or "")}
    return render_template("activities/reservation_form.html", trip=trip, reservation=reservation,
                           form=form, errors=errors, reservation_types=RESERVATION_TYPES,
                           reservation_statuses=RESERVATION_STATUSES,
                           **lists), 400 if errors else 200


@bp.route("/reservations/<int:reservation_id>/delete", methods=["POST"])
@login_required
def delete_reservation(reservation_id):
    reservation = load_reservation(reservation_id)
    if not reservation["can_change"]:
        abort(403)
    with transaction() as cur:
        cur.execute(sql.RESERVATION_DELETE, {"reservation_id": reservation_id, "user_id": _uid()})
        row = cur.fetchone()
    if row is None:
        flash("Only reservations of active trips can be deleted.", "warning")
    else:
        extra = " The expense made from it was kept." if reservation["expense_id"] else ""
        flash(f"Reservation with {row['provider']} deleted.{extra}", "success")
    return redirect(url_for("activities.reservations", trip_id=reservation["trip_id"]))


@bp.route("/reservations/<int:reservation_id>/expense", methods=["GET", "POST"])
@login_required
def to_expense(reservation_id):
    """FR-15: turn a reservation into a shared expense, split equally."""
    reservation = load_reservation(reservation_id)
    if not reservation["can_change"]:
        abort(403)
    back = redirect(url_for("activities.reservations", trip_id=reservation["trip_id"]))
    if reservation["expense_id"]:
        flash("This reservation is already an expense (a reservation is converted only once).", "info")
        return redirect(url_for("expenses.detail", expense_id=reservation["expense_id"]))
    if reservation["status"] == "cancelled" or reservation["cost"] <= 0 \
            or reservation["trip_status"] != "active":
        flash("Only reservations with a cost, that are not cancelled and belong to an active "
              "trip can become an expense.", "warning")
        return back

    members = query(sql.ACTIVE_MEMBERS, {"trip_id": reservation["trip_id"]})
    categories = query(sql.EXPENSE_CATEGORIES)
    member_ids = [m["user_id"] for m in members]
    errors = {}
    if request.method == "POST":
        category_id = _int(request.form.get("category_id"))
        paid_by = _int(request.form.get("paid_by"))
        picked = {_int(v) for v in request.form.getlist("participants")}
        participants = [uid for uid in member_ids if uid in picked]
        if category_id not in {c["category_id"] for c in categories}:
            errors["category_id"] = "Choose a category."
        if paid_by not in member_ids:
            errors["paid_by"] = "Choose the member who paid."
        if not participants:
            errors["participants"] = "Pick at least one participant."
        form = {"category_id": str(category_id or ""), "paid_by": str(paid_by or ""),
                "participants": participants}
        if not errors:
            shares = compute_shares(reservation["cost"], "equal", participants, {})
            try:
                with transaction() as cur:
                    cur.execute(sql.EXPENSE_FROM_RESERVATION, {
                        "reservation_id": reservation_id, "user_id": _uid(),
                        "paid_by": paid_by, "category_id": category_id})
                    row = cur.fetchone()
                    if row is None:
                        raise ChangeRefused
                    # Shares, the sum check (NFR-04) and the notifications use the
                    # SQL of Rabia's expenses module, in the same transaction.
                    cur.execute(expense_sql.SHARES_INSERT, {
                        "expense_id": row["expense_id"], "user_ids": list(shares.keys()),
                        "amounts": list(shares.values())})
                    cur.execute(expense_sql.SHARES_CHECK, {"expense_id": row["expense_id"]})
                    if not cur.fetchone()["ok"]:
                        raise ChangeRefused
                    cur.execute(expense_sql.NOTIFY_ADDED, {"expense_id": row["expense_id"],
                                                           "user_id": _uid()})
            except psycopg2.errors.UniqueViolation:
                # expenses.reservation_id is UNIQUE (FR-15).
                flash("This reservation was already turned into an expense.", "info")
                return back
            except ChangeRefused:
                errors["participants"] = ("The reservation, the trip or the payer changed in the "
                                          "meantime. Nothing was saved.")
            else:
                flash(f"Expense of {row['amount']} {row['currency_code']} recorded from the "
                      f"reservation and split equally between {_count(len(shares), 'member')}.", "success")
                return redirect(url_for("expenses.detail", expense_id=row["expense_id"]))
        flash("The expense was not saved. Check the form below.", "danger")
    else:
        suggested = CATEGORY_FOR_TYPE.get(reservation["reservation_type"])
        category = next((c for c in categories if c["name"] == suggested), None)
        form = {"category_id": str(category["category_id"]) if category else "",
                "paid_by": str(_uid() if _uid() in member_ids else ""),
                "participants": member_ids}
    return render_template("activities/to_expense.html", reservation=reservation,
                           trip=_trip_of(reservation), members=members, categories=categories,
                           form=form, errors=errors,
                           reservation_types=RESERVATION_TYPES), 400 if errors else 200


@bp.errorhandler(403)
@bp.errorhandler(404)
def activity_error(error):
    return render_template("activities/error.html", code=error.code), error.code
