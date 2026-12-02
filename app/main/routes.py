"""Home page: shows that Flask is connected to PostgreSQL and runs raw SQL."""

from flask import Blueprint, render_template

from ..db import query

bp = Blueprint("main", __name__)


@bp.route("/")
def index():
    # Raw SQL through Flask: database version, table sizes and the currency list.
    db_info = query(
        "SELECT current_database() AS name, "
        "       split_part(version(), ' ', 2) AS version, "
        "       (SELECT COUNT(*) FROM users) AS users, "
        "       (SELECT COUNT(*) FROM trips) AS trips, "
        "       (SELECT COUNT(*) FROM activities) AS activities",
        one=True,
    )
    currencies = query(
        "SELECT currency_code, name, symbol, rate_to_try, updated_at "
        "FROM currencies ORDER BY currency_code"
    )
    return render_template("main/index.html", db_info=db_info, currencies=currencies)
