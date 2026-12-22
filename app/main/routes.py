"""Home page: a short introduction for visitors; logged-in users go to their trips."""

from flask import Blueprint, redirect, render_template, session, url_for

from ..db import query

bp = Blueprint("main", __name__)


@bp.route("/")
def index():
    if session.get("user_id"):
        return redirect(url_for("trips.index"))
    # Raw SQL through Flask: a few numbers about what the planner holds.
    stats = query(
        "SELECT (SELECT COUNT(*) FROM trips) AS trips, "
        "       (SELECT COUNT(*) FROM activities) AS activities, "
        "       (SELECT COUNT(*) FROM expenses) AS expenses",
        one=True,
    )
    return render_template("main/index.html", stats=stats)
