"""Admin panel (FR-04). Only accounts with system_role = 'admin' can open it."""

from flask import Blueprint, render_template

from ..auth.decorators import admin_required
from ..db import query

bp = Blueprint("admin", __name__)


@bp.route("/")
@admin_required
def dashboard():
    overview = query(
        "SELECT (SELECT COUNT(*) FROM users WHERE is_active)     AS active_users, "
        "       (SELECT COUNT(*) FROM users WHERE NOT is_active) AS deactivated_users, "
        "       (SELECT COUNT(*) FROM trips)                     AS trips",
        one=True,
    )
    # Q-11: active users without any trip or pending invitation.
    unused_accounts = query(
        "SELECT u.user_id, u.full_name, u.email, u.created_at::date AS registered_on "
        "FROM users u "
        "WHERE u.is_active "
        "  AND NOT EXISTS (SELECT 1 FROM trip_members tm WHERE tm.user_id = u.user_id) "
        "  AND NOT EXISTS (SELECT 1 FROM trip_invitations ti "
        "                  WHERE ti.invited_user_id = u.user_id AND ti.status = 'pending') "
        "ORDER BY u.created_at"
    )
    return render_template("admin/dashboard.html", overview=overview,
                           unused_accounts=unused_accounts)
