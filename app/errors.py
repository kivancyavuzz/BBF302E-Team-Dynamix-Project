"""Error pages for the whole application (NFR-07).

Module blueprints keep their own 403/404 pages with a module-specific text.
These handlers cover everything else: an address that does not exist, a page
opened with the wrong method, a refused form and an unexpected server error,
so the user always sees a page in the application's layout with a way back.
"""

from flask import render_template, session, url_for

MESSAGES = {
    400: ("The request could not be used",
          "The form may have been open for too long or sent from another page. "
          "Go back, reload the page and try again."),
    403: ("You do not have access to this page",
          "Your account cannot open this page. If you think it should, ask an organizer of the trip "
          "or an administrator."),
    404: ("Page not found",
          "The address does not exist, or the item was deleted. Check the link or start again "
          "from your trips."),
    405: ("This page cannot be opened directly",
          "It belongs to a button or a form. Go back and use the button on the page."),
    500: ("Something went wrong on our side",
          "The action was not completed and nothing was changed. Try again in a moment."),
}


def _page(code):
    title, text = MESSAGES[code]
    back = url_for("trips.index") if session.get("user_id") else url_for("main.index")
    try:
        return render_template("error.html", code=code, title=title, text=text, back=back), code
    except Exception:  # the layout itself needs the database; fall back to plain HTML
        return (f"<!doctype html><title>{title}</title><h1>{title}</h1><p>{text}</p>"
                f'<p><a href="{back}">Back</a></p>'), code


def init_app(app):
    for code in MESSAGES:
        app.register_error_handler(code, lambda error, code=code: _page(code))
