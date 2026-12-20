"""Notifications pages (owner: Ömer Faruk Güveloğlu, FR-25).

The bell in the navigation bar, the inbox with filters and paging, opening a
notification (marks it read and goes to the page it is about), mark all as
read, delete one and clear the read ones. All SQL is in sql.py.
"""

from flask import (Blueprint, abort, flash, redirect, render_template, request,
                   session, url_for)

from ..auth.decorators import login_required
from ..db import execute, query
from . import TYPES, sql

bp = Blueprint("notifications", __name__)

PER_PAGE = 25  # NFR-06: 25 rows per page

LABELS = {
    "invitation": "Invitation",
    "expense_added": "Expense added",
    "expense_changed": "Expense changed",
    "activity_deleted": "Activity deleted",
    "payment_to_confirm": "Payment to confirm",
    "payment_status": "Payment answered",
    "reservation_status": "Reservation",
}


def _uid():
    return session["user_id"]


@bp.app_context_processor
def unread_notifications():
    """Number of unread notifications for the bell in the navigation bar."""
    if "user_id" not in session:
        return {}
    row = query(sql.UNREAD_COUNT, {"user_id": session["user_id"]}, one=True)
    return {"unread_notification_count": row["n"] if row else 0}


def _target(n):
    """The page a notification is about."""
    kind, trip_id = n["notif_type"], n["trip_id"]
    if kind == "invitation":
        return url_for("trips.my_invitations")
    if kind == "payment_to_confirm":
        return url_for("payments.index") + "#to-confirm"
    if kind == "payment_status" and trip_id:
        return url_for("payments.trip", trip_id=trip_id) + "#history"
    if kind in ("expense_added", "expense_changed") and trip_id:
        return url_for("expenses.trip_list", trip_id=trip_id)
    if trip_id:
        return url_for("trips.detail", trip_id=trip_id)
    return url_for("notifications.index")


def _back():
    """Return to the inbox with the same filters and page."""
    args = {k: v for k, v in request.form.items() if k in ("unread", "type", "page") and v}
    return redirect(url_for("notifications.index", **args))


@bp.route("/")
@login_required
def index():
    unread_only = request.args.get("unread") == "1"
    kind = request.args.get("type", "")
    if kind not in TYPES:
        kind = ""
    page = min(max(request.args.get("page", 1, type=int), 1), 1_000_000)   # OFFSET is a BIGINT
    rows = query(sql.INBOX, {"user_id": _uid(), "unread_only": unread_only,
                             "notif_type": kind, "limit": PER_PAGE,
                             "offset": (page - 1) * PER_PAGE})
    total = rows[0]["total"] if rows else 0
    pages = max((total + PER_PAGE - 1) // PER_PAGE, 1)
    if page > pages:
        return redirect(url_for("notifications.index", unread="1" if unread_only else None,
                                type=kind or None, page=pages))
    by_type = query(sql.UNREAD_BY_TYPE, {"user_id": _uid()})
    return render_template("notifications/index.html", notifications=rows, total=total,
                           page=page, pages=pages, unread_only=unread_only, kind=kind,
                           by_type=by_type, labels=LABELS)


@bp.route("/<int:notification_id>/open", methods=["POST"])
@login_required
def open_one(notification_id):
    row = execute(sql.MARK_READ, {"notification_id": notification_id, "user_id": _uid()},
                  returning=True)
    if row is None:
        abort(404)
    return redirect(_target(row))


@bp.route("/read-all", methods=["POST"])
@login_required
def read_all():
    execute(sql.MARK_ALL_READ, {"user_id": _uid()})
    flash("All notifications are marked as read.", "success")
    return _back()


@bp.route("/<int:notification_id>/delete", methods=["POST"])
@login_required
def delete(notification_id):
    row = execute(sql.DELETE_ONE, {"notification_id": notification_id, "user_id": _uid()},
                  returning=True)
    flash("Notification deleted." if row else "This notification no longer exists.",
          "success" if row else "info")
    return _back()


@bp.route("/clear-read", methods=["POST"])
@login_required
def clear_read():
    execute(sql.DELETE_READ, {"user_id": _uid()})
    flash("Read notifications deleted.", "success")
    return _back()
