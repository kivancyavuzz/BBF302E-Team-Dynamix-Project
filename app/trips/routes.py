"""Trips module (owner: Burak Ceylan).

FR-06 create a trip, FR-07 list / edit / archive / delete trips (Q-08),
FR-08 stops of the route, FR-09 invitations, FR-10 roles and leaving (Q-09).
All SQL is in sql.py; multi-step changes run in one transaction (db.transaction).
"""

import re
from datetime import date

import psycopg2.errors
from flask import (Blueprint, abort, flash, redirect, render_template, request,
                   session, url_for)

from ..auth.decorators import login_required
from ..db import query, transaction
from ..notifications import notify
from . import sql

bp = Blueprint("trips", __name__)

PHASES = ("upcoming", "ongoing", "past", "archived")
SINGULAR = {"stops": "stop", "activities": "activity", "reservations": "reservation",
            "expenses": "expense"}


class RuleError(Exception):
    """A business rule refused the change; the message is shown to the user."""


def _uid():
    return session["user_id"]


def _text(source, key):
    """A form or query value as text. NUL characters cannot be stored in
    PostgreSQL text, so they are dropped instead of failing the request."""
    return source.get(key, "").replace("\x00", "").strip()


# IANA Region/City names only; Etc/GMT+3 style offsets ignore daylight saving
# (and have an inverted sign), so they are refused like in is_valid_timezone().
ZONE_NAME = re.compile(r"(Africa|America|Antarctica|Asia|Atlantic|Australia|Europe|Indian|Pacific)"
                       r"(/[A-Za-z0-9_+-]+)+")


def _date(value):
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def load_trip(trip_id):
    """The trip with the user's role; 404 if it does not exist or the user is
    not a member (non-members must not even learn that it exists)."""
    trip = query(sql.TRIP_ONE, {"trip_id": trip_id, "user_id": _uid()}, one=True)
    if trip is None or trip["my_role"] is None:
        abort(404)
    return trip


def require_organizer(trip):
    if trip["my_role"] != "organizer":
        abort(403)


def editable(trip):
    """Archived trips are read-only (FR-07)."""
    if trip["status"] != "active":
        flash("This trip is archived and can no longer be changed.", "warning")
        return False
    return True


@bp.app_context_processor
def pending_invitations():
    """Number of open invitations for the navigation bar."""
    if "user_id" not in session:
        return {}
    row = query(sql.PENDING_COUNT, {"user_id": session["user_id"]}, one=True)
    return {"pending_invitation_count": row["n"] if row else 0}


# ---------------------------------------------------------------------------
# FR-07  Trip list (Q-08) with filters
# ---------------------------------------------------------------------------
@bp.route("/")
@login_required
def index():
    city = _text(request.args, "city")[:100]
    phase = request.args.get("phase", "")
    if phase not in PHASES:
        phase = ""
    date_from = _date(request.args.get("from"))
    date_to = _date(request.args.get("to"))
    # User input is matched literally: escape the LIKE wildcards.
    pattern = "%" + city.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    trips = query(sql.TRIP_LIST, {
        "user_id": _uid(), "city": city, "city_pattern": pattern, "phase": phase,
        "date_from": date_from, "date_to": date_to,
    })
    filters = {"city": city, "phase": phase,
               "from": date_from.isoformat() if date_from else "",
               "to": date_to.isoformat() if date_to else ""}
    return render_template("trips/index.html", trips=trips, filters=filters, phases=PHASES)


# ---------------------------------------------------------------------------
# FR-06  Create a trip / FR-07 edit it
# ---------------------------------------------------------------------------
def _read_trip_form(currencies):
    form = {k: _text(request.form, k)
            for k in ("name", "description", "start_date", "end_date", "base_currency")}
    errors = {}
    if not form["name"]:
        errors["name"] = "Give the trip a name."
    elif len(form["name"]) > 100:
        errors["name"] = "The name can be at most 100 characters."
    start, end = _date(form["start_date"]), _date(form["end_date"])
    if start is None:
        errors["start_date"] = "Pick a start date."
    if end is None:
        errors["end_date"] = "Pick an end date."
    elif start and end < start:
        errors["end_date"] = "The trip cannot end before it starts."
    if form["base_currency"] not in {c["currency_code"] for c in currencies}:
        errors["base_currency"] = "Choose the currency the trip's money is counted in."
    values = dict(form, start_date=start, end_date=end,
                  description=form["description"] or None, user_id=_uid())
    return form, errors, values


@bp.route("/new", methods=["GET", "POST"])
@login_required
def create():
    currencies = query(sql.CURRENCIES)
    if request.method == "POST":
        form, errors, values = _read_trip_form(currencies)
        if not errors:
            try:
                # FR-06: the trip and its creator as first organizer, one transaction.
                with transaction() as cur:
                    cur.execute(sql.TRIP_INSERT, values)
                    trip_id = cur.fetchone()["trip_id"]
                    cur.execute(sql.ORGANIZER_INSERT, {"trip_id": trip_id, "user_id": _uid()})
            except psycopg2.errors.CheckViolation:
                errors["end_date"] = "The trip cannot end before it starts."
            except psycopg2.errors.ForeignKeyViolation:
                errors["base_currency"] = "Unknown currency."
            else:
                flash(f"Trip “{form['name']}” created. Add its stops and invite your friends.",
                      "success")
                return redirect(url_for("trips.detail", trip_id=trip_id))
        return render_template("trips/form.html", form=form, errors=errors,
                               currencies=currencies, trip=None), 400
    return render_template("trips/form.html", form={"base_currency": "TRY"}, errors={},
                           currencies=currencies, trip=None)


@bp.route("/<int:trip_id>/edit", methods=["GET", "POST"])
@login_required
def edit(trip_id):
    trip = load_trip(trip_id)
    require_organizer(trip)
    if not editable(trip):
        return redirect(url_for("trips.detail", trip_id=trip_id))
    currencies = query(sql.CURRENCIES)
    if request.method == "POST":
        form, errors, values = _read_trip_form(currencies)
        if trip["has_money"] and form["base_currency"] != trip["base_currency"]:
            errors["base_currency"] = ("The base currency cannot change once expenses or "
                                       "payments are recorded: they were converted into it.")
        if not errors:
            values["trip_id"] = trip_id
            try:
                with transaction() as cur:
                    cur.execute(sql.LOCK_TRIP, values)   # no stop is added meanwhile
                    cur.execute(sql.OUTSIDE_NEW_DATES, values)
                    counts = {kind: n for kind, n in cur.fetchone().items() if n}
                    if counts:
                        outside = [f"{n} {kind if n != 1 else SINGULAR[kind]}"
                                   for kind, n in counts.items()]
                        them = "it" if sum(counts.values()) == 1 else "them"
                        raise RuleError(f"{', '.join(outside)} would fall outside the new "
                                        f"dates. Move or delete {them} first.")
                    cur.execute(sql.TRIP_UPDATE, values)
                    if cur.rowcount == 0:
                        raise RuleError("The trip could not be changed. Reload the page "
                                        "and try again.")
            except RuleError as e:
                # Shown under the date that was changed (the start date if both were).
                end_only = (form["start_date"] == trip["start_date"].isoformat()
                            and form["end_date"] != trip["end_date"].isoformat())
                errors["end_date" if end_only else "start_date"] = str(e)
            except psycopg2.errors.CheckViolation:
                errors["end_date"] = "The trip cannot end before it starts."
            else:
                flash("Trip updated.", "success")
                return redirect(url_for("trips.detail", trip_id=trip_id))
        return render_template("trips/form.html", form=form, errors=errors,
                               currencies=currencies, trip=trip), 400
    form = {"name": trip["name"], "description": trip["description"] or "",
            "start_date": trip["start_date"].isoformat(),
            "end_date": trip["end_date"].isoformat(), "base_currency": trip["base_currency"]}
    return render_template("trips/form.html", form=form, errors={},
                           currencies=currencies, trip=trip)


# ---------------------------------------------------------------------------
# Trip page: route, members, invitations
# ---------------------------------------------------------------------------
@bp.route("/<int:trip_id>")
@login_required
def detail(trip_id):
    trip = load_trip(trip_id)
    params = {"trip_id": trip_id, "user_id": _uid()}
    stops = query(sql.STOPS, params)
    members = query(sql.MEMBERS, params)
    invitations = query(sql.INVITATIONS_OF_TRIP, params) if trip["my_role"] == "organizer" else []
    sole = query(sql.SOLE_ORGANIZER_TRIPS, params)
    i_am_sole = any(t["trip_id"] == trip_id for t in sole)
    return render_template("trips/detail.html", trip=trip, stops=stops, members=members,
                           invitations=invitations, i_am_sole=i_am_sole,
                           time_zones=query(sql.TIME_ZONES), stop_form={}, stop_errors={},
                           invite_email="", invite_error=None)


@bp.route("/<int:trip_id>/archive", methods=["POST"])
@login_required
def archive(trip_id):
    trip = load_trip(trip_id)
    require_organizer(trip)
    with transaction() as cur:
        cur.execute(sql.TRIP_ARCHIVE, {"trip_id": trip_id, "user_id": _uid()})
        done = cur.rowcount == 1
        if done:
            cur.execute(sql.INVITATIONS_CANCEL_OPEN, {"trip_id": trip_id})
    flash("Trip archived. It stays readable but can no longer be changed." if done
          else "This trip is already archived.", "success" if done else "info")
    return redirect(url_for("trips.detail", trip_id=trip_id))


@bp.route("/<int:trip_id>/delete", methods=["POST"])
@login_required
def delete(trip_id):
    trip = load_trip(trip_id)
    require_organizer(trip)
    try:
        with transaction() as cur:
            cur.execute(sql.TRIP_DELETE, {"trip_id": trip_id, "user_id": _uid()})
            row = cur.fetchone()
    except psycopg2.errors.ForeignKeyViolation:
        row = None   # ON DELETE RESTRICT on expenses / payments
    if row is None:
        flash("A trip with expenses or payments cannot be deleted, so its money "
              "history stays complete. Archive it instead.", "danger")
        return redirect(url_for("trips.detail", trip_id=trip_id))
    flash(f"Trip “{row['name']}” deleted with its stops, members and invitations.", "success")
    return redirect(url_for("trips.index"))


# ---------------------------------------------------------------------------
# FR-08  Stops of the route
# ---------------------------------------------------------------------------
def _read_stop_form(trip):
    form = {k: _text(request.form, k)
            for k in ("city", "country", "timezone", "arrival_date", "departure_date")}
    errors = {}
    for key, label in (("city", "city"), ("country", "country")):
        if not form[key]:
            errors[key] = f"Enter the {label}."
        elif len(form[key]) > 100:
            errors[key] = f"The {label} can be at most 100 characters."
    if not form["timezone"]:
        errors["timezone"] = "Choose the time zone of the city, e.g. Asia/Tokyo."
    elif len(form["timezone"]) > 64 or not ZONE_NAME.fullmatch(form["timezone"]):
        errors["timezone"] = "Unknown time zone. Use a Region/City name such as Europe/Rome."
    arrival, departure = _date(form["arrival_date"]), _date(form["departure_date"])
    if arrival is None:
        errors["arrival_date"] = "Pick the arrival date."
    if departure is None:
        errors["departure_date"] = "Pick the departure date."
    if arrival and departure:
        if departure < arrival:
            errors["departure_date"] = "Departure cannot be before arrival."
        elif arrival < trip["start_date"] or departure > trip["end_date"]:
            field = "arrival_date" if arrival < trip["start_date"] else "departure_date"
            errors[field] = (f"The stop must lie inside the trip "
                             f"({trip['start_date']:%d %b} – {trip['end_date']:%d %b %Y}).")
    values = dict(form, arrival_date=arrival, departure_date=departure, trip_id=trip["trip_id"])
    return form, errors, values


def _render_detail_with(trip, **overrides):
    params = {"trip_id": trip["trip_id"], "user_id": _uid()}
    sole = query(sql.SOLE_ORGANIZER_TRIPS, params)
    ctx = dict(trip=trip, stops=query(sql.STOPS, params), members=query(sql.MEMBERS, params),
               invitations=query(sql.INVITATIONS_OF_TRIP, params),
               i_am_sole=any(t["trip_id"] == trip["trip_id"] for t in sole),
               time_zones=query(sql.TIME_ZONES), stop_form={}, stop_errors={},
               invite_email="", invite_error=None)
    ctx.update(overrides)
    return render_template("trips/detail.html", **ctx), 400


@bp.route("/<int:trip_id>/stops", methods=["POST"])
@login_required
def add_stop(trip_id):
    trip = load_trip(trip_id)
    require_organizer(trip)
    if not editable(trip):
        return redirect(url_for("trips.detail", trip_id=trip_id))
    form, errors, values = _read_stop_form(trip)
    if not errors:
        try:
            with transaction() as cur:
                cur.execute(sql.LOCK_TRIP, values)   # concurrent adds get distinct numbers
                cur.execute(sql.STOP_INSERT, values)
                if cur.rowcount == 0:
                    raise RuleError("The stop must lie inside the trip's dates.")
        except psycopg2.errors.CheckViolation:
            errors["timezone"] = "Unknown time zone. Use a Region/City name such as Europe/Rome."
        except RuleError as e:
            errors["arrival_date"] = str(e)
        else:
            flash(f"{form['city']} added to the route.", "success")
            return redirect(url_for("trips.detail", trip_id=trip_id) + "#route")
    return _render_detail_with(trip, stop_form=form, stop_errors=errors)


@bp.route("/<int:trip_id>/stops/<int:destination_id>/edit", methods=["GET", "POST"])
@login_required
def edit_stop(trip_id, destination_id):
    trip = load_trip(trip_id)
    require_organizer(trip)
    if not editable(trip):
        return redirect(url_for("trips.detail", trip_id=trip_id))
    stop = query(sql.STOP_ONE, {"trip_id": trip_id, "destination_id": destination_id}, one=True)
    if stop is None:
        abort(404)
    time_zones = query(sql.TIME_ZONES)
    if request.method == "POST":
        form, errors, values = _read_stop_form(trip)
        if not errors:
            values["destination_id"] = destination_id
            try:
                with transaction() as cur:
                    cur.execute(sql.LOCK_TRIP, values)
                    cur.execute(sql.STOP_UPDATE, values)
                    if cur.rowcount == 0:
                        raise RuleError("The stop must lie inside the trip's dates.")
            except psycopg2.errors.CheckViolation:
                errors["timezone"] = "Unknown time zone. Use a Region/City name such as Europe/Rome."
            except RuleError as e:
                errors["arrival_date"] = str(e)
            else:
                flash(f"Stop {stop['stop_order']} updated.", "success")
                return redirect(url_for("trips.detail", trip_id=trip_id) + "#route")
        return render_template("trips/stop_form.html", trip=trip, stop=stop, form=form,
                               errors=errors, time_zones=time_zones), 400
    form = {"city": stop["city"], "country": stop["country"], "timezone": stop["timezone"],
            "arrival_date": stop["arrival_date"].isoformat(),
            "departure_date": stop["departure_date"].isoformat()}
    return render_template("trips/stop_form.html", trip=trip, stop=stop, form=form, errors={},
                           time_zones=time_zones)


@bp.route("/<int:trip_id>/stops/<int:destination_id>/delete", methods=["POST"])
@login_required
def delete_stop(trip_id, destination_id):
    trip = load_trip(trip_id)
    require_organizer(trip)
    if not editable(trip):
        return redirect(url_for("trips.detail", trip_id=trip_id))
    params = {"trip_id": trip_id, "destination_id": destination_id}
    with transaction() as cur:
        cur.execute(sql.LOCK_TRIP, params)
        cur.execute(sql.STOP_DELETE, params)
        row = cur.fetchone()
        if row:
            # close the gap in the numbering: 1, 2, (3), 4 -> 1, 2, 3
            cur.execute(sql.STOPS_PARK_AFTER, {"trip_id": trip_id, "stop_order": row["stop_order"]})
            cur.execute(sql.STOPS_CLOSE_GAP, {"trip_id": trip_id})
    if row:
        flash(f"{row['city']} removed from the route.", "success")
    return redirect(url_for("trips.detail", trip_id=trip_id) + "#route")


@bp.route("/<int:trip_id>/stops/<int:destination_id>/move", methods=["POST"])
@login_required
def move_stop(trip_id, destination_id):
    trip = load_trip(trip_id)
    require_organizer(trip)
    if not editable(trip):
        return redirect(url_for("trips.detail", trip_id=trip_id))
    step = -1 if request.form.get("direction") == "up" else 1
    with transaction() as cur:
        cur.execute(sql.LOCK_TRIP, {"trip_id": trip_id})
        cur.execute(sql.STOP_ONE, {"trip_id": trip_id, "destination_id": destination_id})
        stop = cur.fetchone()
        if stop is None:
            abort(404)
        cur.execute(sql.STOP_NEIGHBOUR, {"trip_id": trip_id,
                                         "stop_order": stop["stop_order"] + step})
        other = cur.fetchone()
        if other:
            # UNIQUE (trip_id, stop_order) is checked row by row: park both
            # stops at +1000 first, then give them their swapped numbers.
            cur.execute(sql.STOPS_PARK_TWO, {"trip_id": trip_id, "a": stop["destination_id"],
                                             "b": other["destination_id"]})
            cur.execute(sql.STOP_SET_ORDER, {"destination_id": stop["destination_id"],
                                             "stop_order": other["stop_order"]})
            cur.execute(sql.STOP_SET_ORDER, {"destination_id": other["destination_id"],
                                             "stop_order": stop["stop_order"]})
    return redirect(url_for("trips.detail", trip_id=trip_id) + "#route")


# ---------------------------------------------------------------------------
# FR-09  Invitations
# ---------------------------------------------------------------------------
@bp.route("/<int:trip_id>/invitations", methods=["POST"])
@login_required
def invite(trip_id):
    trip = load_trip(trip_id)
    require_organizer(trip)
    if not editable(trip):
        return redirect(url_for("trips.detail", trip_id=trip_id))
    email = _text(request.form, "email").lower()[:255]
    user = query(sql.USER_BY_EMAIL, {"email": email}, one=True) if email else None
    error = None
    if user is None or not user["is_active"]:
        error = "No active account uses this e-mail address."
    elif user["user_id"] == _uid():
        error = "You are already in this trip."
    else:
        with transaction() as cur:
            cur.execute(sql.INVITE, {"trip_id": trip_id, "user_id": _uid(),
                                     "invitee_id": user["user_id"]})
            if cur.rowcount == 1:
                notify(cur, user["user_id"], trip_id, "invitation",
                       f"{session['full_name']} invited you to “{trip['name']}”.")
                invited = True
            else:
                invited = False
        if invited:
            flash(f"Invitation sent to {user['full_name']}.", "success")
            return redirect(url_for("trips.detail", trip_id=trip_id) + "#invitations")
        error = (f"{user['full_name']} is already a member or already has a pending "
                 f"invitation to this trip.")
    return _render_detail_with(trip, invite_email=email, invite_error=error)


@bp.route("/<int:trip_id>/invitations/<int:invitation_id>/cancel", methods=["POST"])
@login_required
def cancel_invitation(trip_id, invitation_id):
    trip = load_trip(trip_id)
    require_organizer(trip)
    if not editable(trip):
        return redirect(url_for("trips.detail", trip_id=trip_id))
    with transaction() as cur:
        cur.execute(sql.CANCEL, {"trip_id": trip_id, "invitation_id": invitation_id,
                                 "user_id": _uid()})
        done = cur.rowcount == 1
    flash("Invitation cancelled." if done else "This invitation was already answered.",
          "success" if done else "info")
    return redirect(url_for("trips.detail", trip_id=trip_id) + "#invitations")


@bp.route("/invitations")
@login_required
def my_invitations():
    invitations = query(sql.MY_INVITATIONS, {"user_id": _uid()})
    return render_template("trips/invitations.html", invitations=invitations)


@bp.route("/invitations/<int:invitation_id>/accept", methods=["POST"])
@login_required
def accept(invitation_id):
    with transaction() as cur:
        cur.execute(sql.ACCEPT, {"invitation_id": invitation_id, "user_id": _uid()})
        row = cur.fetchone()
        if row:
            notify(cur, row["invited_by"], row["trip_id"], "invitation",
                   f"{session['full_name']} accepted your invitation to “{row['trip_name']}”.")
    if row is None:
        flash("This invitation is no longer open.", "info")
        return redirect(url_for("trips.my_invitations"))
    flash(f"Welcome to “{row['trip_name']}”!", "success")
    return redirect(url_for("trips.detail", trip_id=row["trip_id"]))


@bp.route("/invitations/<int:invitation_id>/decline", methods=["POST"])
@login_required
def decline(invitation_id):
    with transaction() as cur:
        cur.execute(sql.DECLINE, {"invitation_id": invitation_id, "user_id": _uid()})
        row = cur.fetchone()
        if row:
            notify(cur, row["invited_by"], row["trip_id"], "invitation",
                   f"{session['full_name']} declined your invitation to “{row['trip_name']}”.")
    flash("Invitation declined." if row else "This invitation is no longer open.",
          "success" if row else "info")
    return redirect(url_for("trips.my_invitations"))


# ---------------------------------------------------------------------------
# FR-10  Roles, removing members, leaving
# ---------------------------------------------------------------------------
@bp.route("/<int:trip_id>/members/<int:member_id>/role", methods=["POST"])
@login_required
def change_role(trip_id, member_id):
    trip = load_trip(trip_id)
    require_organizer(trip)
    if not editable(trip):
        return redirect(url_for("trips.detail", trip_id=trip_id))
    params = {"trip_id": trip_id, "member_id": member_id, "user_id": _uid()}
    promote = request.form.get("role") == "organizer"
    with transaction() as cur:
        cur.execute(sql.LOCK_TRIP, params)          # serialise role changes (TA feedback)
        cur.execute(sql.PROMOTE if promote else sql.DEMOTE, params)
        done = cur.rowcount == 1
        if not done:
            cur.execute(sql.IS_MEMBER, params)
            is_member = cur.fetchone() is not None
    if done:
        flash("Role updated.", "success")
    elif not is_member:
        flash("Not changed: this person is not a member of the trip.", "warning")
    else:
        flash("Not changed: a trip always needs at least one organizer." if not promote
              else "Not changed: the member is already an organizer.", "warning")
    if not promote and member_id == _uid() and done:
        return redirect(url_for("trips.detail", trip_id=trip_id))
    return redirect(url_for("trips.detail", trip_id=trip_id) + "#members")


def _remove(trip_id, member_id, currency):
    """Leave / remove a member in one transaction, after locking the trip."""
    params = {"trip_id": trip_id, "member_id": member_id}
    with transaction() as cur:
        cur.execute(sql.LOCK_TRIP, params)
        cur.execute(sql.MEMBER_STATE, params)
        state = cur.fetchone()
        if state is None:
            raise RuleError("This person is not a member of the trip.")
        if state["sole_organizer"]:
            raise RuleError("The only organizer cannot leave. Make another member an "
                            "organizer first (Q-09).")
        if abs(state["balance"]) >= 0.01:
            who = "You still have" if member_id == _uid() else f"{state['full_name']} still has"
            raise RuleError(f"{who} an open balance of {state['balance']:+,.2f} {currency}. "
                            f"Settle up before leaving the trip.")
        if state["pending_payments"]:
            who = "You have" if member_id == _uid() else f"{state['full_name']} has"
            raise RuleError(f"{who} a payment that is still waiting for confirmation. "
                            f"Confirm, reject or withdraw it before leaving the trip.")
        cur.execute(sql.PARTICIPATIONS_DELETE, params)
        cur.execute(sql.MEMBER_DELETE, params)
        if cur.rowcount != 1:
            raise RuleError("The membership could not be removed.")
        return state["full_name"]


@bp.route("/<int:trip_id>/members/<int:member_id>/remove", methods=["POST"])
@login_required
def remove_member(trip_id, member_id):
    trip = load_trip(trip_id)
    require_organizer(trip)
    if not editable(trip):
        return redirect(url_for("trips.detail", trip_id=trip_id))
    if member_id == _uid():
        return leave(trip_id)
    try:
        name = _remove(trip_id, member_id, trip["base_currency"])
    except RuleError as e:
        flash(str(e), "danger")
    else:
        flash(f"{name} was removed from the trip.", "success")
    return redirect(url_for("trips.detail", trip_id=trip_id) + "#members")


@bp.route("/<int:trip_id>/leave", methods=["POST"])
@login_required
def leave(trip_id):
    trip = load_trip(trip_id)
    if not editable(trip):
        return redirect(url_for("trips.detail", trip_id=trip_id))
    try:
        _remove(trip_id, _uid(), trip["base_currency"])
    except RuleError as e:
        flash(str(e), "danger")
        return redirect(url_for("trips.detail", trip_id=trip_id) + "#members")
    flash(f"You left “{trip['name']}”.", "success")
    return redirect(url_for("trips.index"))


@bp.errorhandler(403)
@bp.errorhandler(404)
def trip_error(error):
    """Friendly pages for trips that do not exist / are not yours (404) and
    for actions only organizers may take (403)."""
    return render_template("trips/error.html", code=error.code), error.code
