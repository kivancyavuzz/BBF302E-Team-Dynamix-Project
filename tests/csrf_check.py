"""CSRF protection test (NFR-03).

Checks that every POST form of every template carries the CSRF token, that
the pages really render it with the token of the session, and that a POST
without the token or with a wrong one is refused with HTTP 400 before any SQL
runs. It needs the seed data and the database settings of .env:

    python tests/csrf_check.py

The test changes nothing in the database. Exit code 0 means every check passed.
"""

import os
import pathlib
import re
import sys

import psycopg2

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)
from app import create_app  # noqa: E402
from app.auth.csrf import FIELD, SESSION_KEY  # noqa: E402
from app.config import Config  # noqa: E402

app = create_app()
conn = psycopg2.connect(host=Config.DB_HOST, port=Config.DB_PORT, dbname=Config.DB_NAME,
                        user=Config.DB_USER, password=Config.DB_PASSWORD)
conn.autocommit = True
failures = []

POST_FORM = re.compile(r'<form\b[^>]*method\s*=\s*"post"[^>]*>(.*?)</form>', re.I | re.S)
TOKEN_INPUT = re.compile(r'name="csrf_token"\s+value="([^"]*)"')


def check(ok, label):
    print(("PASS  " if ok else "FAIL  ") + label)
    if not ok:
        failures.append(label)


def db(sql, params=()):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    return row[0] if row else None


def session_token(client):
    with client.session_transaction() as s:
        return s.get(SESSION_KEY, "")


def login(email, password):
    c = app.test_client()
    c.get("/auth/login")
    r = c.post("/auth/login", data={"email": email, "password": password,
                                    FIELD: session_token(c)})
    assert r.status_code in (302, 303), f"login failed for {email}"
    return c


# 1. Every POST form in the templates has the hidden token field -------------
templates = pathlib.Path(ROOT, "app", "templates")
missing, total = [], 0
for path in sorted(templates.rglob("*.html")):
    for body in POST_FORM.findall(path.read_text(encoding="utf-8")):
        total += 1
        if 'name="csrf_token"' not in body:
            missing.append(path.relative_to(templates).as_posix())
check(total >= 50 and not missing,
      f"all {total} POST forms in app/templates carry the csrf_token field"
      + (f" (missing in {', '.join(missing)})" if missing else ""))

# 2. The rendered pages carry the session's token in every POST form --------
demo = login("demo@teamdynamix.test", "Demo123!")
admin = login("admin@teamdynamix.test", "Admin123!")
activity = db("SELECT MIN(activity_id) FROM activities WHERE trip_id = 19")
expense = db("SELECT MIN(expense_id) FROM expenses WHERE trip_id = 19 AND created_by = 3")
pages = [(demo, p) for p in ("/account/", "/account/deactivate", "/trips/new", "/trips/19",
                             "/trips/19/edit", "/trips/invitations", "/activities/trip/19",
                             "/activities/trip/19/plan", "/activities/trip/19/new",
                             f"/activities/{activity}", "/activities/trip/27/reservations",
                             "/activities/trip/27/reservations/new", "/expenses/trip/19/new",
                             f"/expenses/{expense}", "/payments/", "/payments/trip/19",
                             "/notifications/")]
pages += [(admin, p) for p in ("/admin/users/3", "/admin/currencies", "/admin/currencies/EUR/edit",
                               "/admin/lookups/categories", "/admin/lookups/activity-types")]
forms = 0
for client, path in pages:
    html = client.get(path).get_data(as_text=True)
    token = session_token(client)
    for body in POST_FORM.findall(html):
        forms += 1
        found = TOKEN_INPUT.search(body)
        if not found or found.group(1) != token:
            check(False, f"{path}: a POST form without the session's token")
            break
check(forms > 0 and not any(f.startswith("/") for f in failures),
      f"{forms} rendered POST forms on {len(pages)} pages carry the session's token")

# 3. A POST without the token or with a wrong one is refused, nothing changes --
phone = db("SELECT phone FROM users WHERE user_id = 3")
form = {"full_name": "Demo User", "phone": "+90 555 000 00 00", "preferred_currency": "TRY"}
r = demo.post("/account/", data=form)
check(r.status_code == 400 and db("SELECT phone FROM users WHERE user_id = 3") == phone,
      "POST /account/ without a token: 400, profile unchanged")
r = demo.post("/account/", data=dict(form, **{FIELD: "forged-token"}))
check(r.status_code == 400 and db("SELECT phone FROM users WHERE user_id = 3") == phone,
      "POST /account/ with a wrong token: 400, profile unchanged")
check("could not be sent" in r.get_data(as_text=True), "the refusal page explains what happened")

categories = db("SELECT COUNT(*) FROM expense_categories")
r = admin.post("/admin/lookups/categories", data={"name": "CSRF test", "description": ""})
check(r.status_code == 400 and db("SELECT COUNT(*) FROM expense_categories") == categories,
      "POST /admin/lookups/categories without a token: 400, no row inserted")

token_of_demo = session_token(demo)
r = admin.post("/admin/lookups/categories",
               data={"name": "CSRF test", "description": "", FIELD: token_of_demo})
check(r.status_code == 400 and db("SELECT COUNT(*) FROM expense_categories") == categories,
      "a token of another session is refused: 400, no row inserted")

guest = app.test_client()
r = guest.post("/auth/login", data={"email": "demo@teamdynamix.test", "password": "Demo123!"})
with guest.session_transaction() as s:
    logged_in = "user_id" in s
check(r.status_code == 400 and not logged_in, "POST /auth/login without a token: 400, not logged in")

# 4. With the right token the same request works ----------------------------
r = demo.post("/account/", data={"full_name": "Demo User", "phone": phone or "",
                                 "preferred_currency": db("SELECT preferred_currency FROM users WHERE user_id = 3"),
                                 FIELD: session_token(demo)})
check(r.status_code in (200, 302, 303), "POST /account/ with the session's token is accepted")
check(demo.get("/trips/").status_code == 200, "GET requests need no token")

print()
print("All checks passed." if not failures else f"{len(failures)} check(s) failed.")
sys.exit(1 if failures else 0)
