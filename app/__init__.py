"""Flask application factory for Team Dynamix.

Every module talks to PostgreSQL through app/db.py with raw, parameterized
SQL (psycopg2). No ORM is used.
"""

from flask import Flask

from .config import Config
from . import db
from .auth import csrf
from . import errors
from .covers import cover_photo


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)

    db.init_app(app)
    csrf.init_app(app)      # NFR-03: every POST must carry the session's CSRF token
    errors.init_app(app)    # NFR-07: error pages in the application layout
    app.jinja_env.globals["cover_photo"] = cover_photo

    # One blueprint per module (NFR-08). Teammates add theirs here,
    # e.g. trips, activities, expenses, payments.
    from .main.routes import bp as main_bp
    from .auth.routes import bp as auth_bp
    from .admin.routes import bp as admin_bp
    from .trips.routes import bp as trips_bp
    from .activities.routes import bp as activities_bp
    from .account.routes import bp as account_bp
    from .expenses.routes import bp as expenses_bp
    from .payments.routes import bp as payments_bp
    from .notifications.routes import bp as notifications_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp, url_prefix="/auth")
    app.register_blueprint(admin_bp, url_prefix="/admin")
    app.register_blueprint(trips_bp, url_prefix="/trips")
    app.register_blueprint(activities_bp, url_prefix="/activities")
    app.register_blueprint(account_bp, url_prefix="/account")
    app.register_blueprint(expenses_bp, url_prefix="/expenses")
    app.register_blueprint(payments_bp, url_prefix="/payments")
    app.register_blueprint(notifications_bp, url_prefix="/notifications")

    return app
