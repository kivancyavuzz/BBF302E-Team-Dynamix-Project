"""Notifications module (owner: Ömer Faruk Güveloğlu, FR-24).

Other modules create notifications with notify(), inside their own
transaction, so the event and its notification are saved together:

    from ..notifications import notify
    with transaction() as cur:
        cur.execute(sql.EXPENSE_INSERT, values)
        ...
        notify(cur, member_id, trip_id, "expense_added",
               f"{session['full_name']} added “Dinner” to “{trip['name']}”.")
"""

from . import sql

TYPES = ("invitation", "expense_added", "expense_changed", "activity_deleted",
         "payment_to_confirm", "payment_status", "reservation_status")


def notify(cur, user_id, trip_id, notif_type, message):
    """Insert one notification with the caller's cursor (same transaction).

    trip_id may be None. The CHECK constraint on notif_type refuses a type
    that is not in TYPES; the message is cut to 255 characters.
    """
    cur.execute(sql.INSERT, {"user_id": user_id, "trip_id": trip_id,
                             "notif_type": notif_type, "message": message})
    return cur.fetchone()["notification_id"]
