"""End-to-end test of payments, balances and notifications
(FR-21 - FR-25, Q-01, Q-02, Q-12; owner: Ömer Faruk Güveloğlu).

Drives the real Flask application through its routes, as a user would with
the browser, and checks the database after every step. It needs the seed data
(sql/schema.sql, then sql/data/01 - 05) and the database settings of .env:

    python tests/payments_e2e.py

The test registers its own four users and gives them one trip with one
expense. It deletes all of them at the end (also after an error), so the
database is left as it was. Exit code 0 means every check passed.
"""

import html
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal

import psycopg2

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import create_app  # noqa: E402
from app.auth.csrf import FIELD as CSRF_FIELD, SESSION_KEY as CSRF_KEY  # noqa: E402
from app.config import Config  # noqa: E402

app = create_app()
failures = []
PASSWORD = "Payments123!"
MAIL = "e2e-pay-%s@teamdynamix.test"
TRIP_NAME = "E2E Payments Trip"
TODAY = date.today().isoformat()


def connect():
    return psycopg2.connect(host=Config.DB_HOST, port=Config.DB_PORT, dbname=Config.DB_NAME,
                            user=Config.DB_USER, password=Config.DB_PASSWORD)


conn = connect()
conn.autocommit = True


def db(sql, params=()):
    """Run one statement; the first column of the first row, if there is one."""
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone() if cur.description else None
    return row[0] if row else None


def check(ok, label):
    print(("PASS  " if ok else "FAIL  ") + label)
    if not ok:
        failures.append(label)


class User:
    """A registered user in a logged-in browser session."""

    def __init__(self, name):
        self.name, email = f"E2E {name}", MAIL % name.lower()
        self.c = app.test_client()
        self.c.get("/auth/register")                 # the form brings the CSRF token
        self.post("/auth/register", {"full_name": self.name, "email": email,
                                     "password": PASSWORD, "confirm": PASSWORD})
        r = self.post("/auth/login", {"email": email, "password": PASSWORD})
        assert r.status_code in (302, 303), f"login failed for {email}"
        self.id = db("SELECT user_id FROM users WHERE email = %s", (email,))

    def token(self):
        with self.c.session_transaction() as s:
            token = s.get(CSRF_KEY)
        if not token:
            self.c.get("/auth/login")                # any page with a form creates the token
            with self.c.session_transaction() as s:
                token = s.get(CSRF_KEY, "")
        return token

    def get(self, path):
        return self.c.get(path)

    def post(self, path, data=None, follow=False):
        return self.c.post(path, data=dict(data or {}, **{CSRF_FIELD: self.token()}),
                           follow_redirects=follow)

    def unread(self, kind):
        return db("SELECT COUNT(*) FROM notifications WHERE user_id = %s AND notif_type = %s "
                  "AND NOT is_read", (self.id, kind))


def text(r):
    return html.unescape(r.get_data(as_text=True))


def answer_form(page, payment_id, action):
    """The hidden fields of a Confirm / Reject button, as the browser sends them."""
    m = re.search(rf'<form[^>]*action="/payments/{payment_id}/{action}"[^>]*>(.*?)</form>',
                  page, re.S)
    assert m, f"no {action} button for payment {payment_id}"
    return {k: html.unescape(v) for k, v in
            re.findall(r'type="hidden" name="(\w+)" value="([^"]*)"', m.group(1))
            if k != CSRF_FIELD}


def payment(payment_id, column):
    return db(f"SELECT {column} FROM payments WHERE payment_id = %s", (payment_id,))


def run():
    anna, ben, cem, dora = (User(n) for n in ("Anna", "Ben", "Cem", "Dora"))

    # The trip: Anna (organizer), Ben and Cem; Dora stays outside. Anna paid 300 EUR
    # for the three of them, so Ben and Cem owe 100 EUR each.
    tid = db("INSERT INTO trips (name, start_date, end_date, base_currency, created_by) "
             "VALUES (%s, CURRENT_DATE - 5, CURRENT_DATE - 1, 'EUR', %s) RETURNING trip_id",
             (TRIP_NAME, anna.id))
    for user, role in ((anna, "organizer"), (ben, "member"), (cem, "member")):
        db("INSERT INTO trip_members (trip_id, user_id, member_role) VALUES (%s, %s, %s)",
           (tid, user.id, role))
    eid = db("INSERT INTO expenses (trip_id, category_id, paid_by, created_by, description, amount, "
             "currency_code, exchange_rate, expense_date, split_method) VALUES (%s, "
             "(SELECT MIN(category_id) FROM expense_categories), %s, %s, 'E2E hotel', 300, 'EUR', 1, "
             "CURRENT_DATE - 3, 'equal') RETURNING expense_id", (tid, anna.id, anna.id))
    for user in (anna, ben, cem):
        db("INSERT INTO expense_shares (expense_id, user_id, share_amount) VALUES (%s, %s, 100)",
           (eid, user.id))

    page = f"/payments/trip/{tid}"
    count = lambda: db("SELECT COUNT(*) FROM payments WHERE trip_id = %s", (tid,))  # noqa: E731
    newest = lambda: db("SELECT MAX(payment_id) FROM payments WHERE trip_id = %s", (tid,))  # noqa: E731

    def balances():
        """{user_id: balance} with the SQL of the page (Q-01)."""
        from app.payments.sql import BALANCES
        with conn.cursor() as cur:
            cur.execute(BALANCES, {"trip_id": tid})
            names = [d[0] for d in cur.description]
            return {r[names.index("user_id")]: r[names.index("balance")] for r in cur.fetchall()}

    def form(receiver, amount="40", **other):
        return dict({"receiver_id": receiver.id, "amount": amount, "currency_code": "EUR",
                     "payment_date": TODAY, "method": "cash", "note": ""}, **other)

    # -- access ---------------------------------------------------------------
    visitor = app.test_client().get("/payments/")
    check(visitor.status_code in (302, 303) and "/auth/login" in visitor.headers["Location"],
          "a visitor who is not logged in is sent to the login page")
    check(dora.get(page).status_code == 404, "a non-member gets 404 on the balances of a trip")
    check(dora.post(page + "/new", form(anna)).status_code == 404 and count() == 0,
          "a non-member cannot record a payment in the trip")

    # -- FR-21 / FR-22: balances and settlement ---------------------------------
    b = balances()
    check((b[anna.id], b[ben.id], b[cem.id]) == (200, -100, -100), "Q-01: balances +200 / -100 / -100")
    check(sum(b.values()) == 0, "Q-01: the balances of the trip add up to 0")
    shown = text(ben.get(page))
    check(shown.count("I paid this") == 1 and f"to={anna.id}&amount=100.00" in shown,
          "Q-02: Ben sees his own suggestion (100 EUR to Anna) with a prefilled link")
    check('value="100.00"' in text(ben.get(f"{page}?to={anna.id}&amount=100.00")),
          "the settlement suggestion fills in the payment form")

    # -- FR-23 CREATE: validation -----------------------------------------------
    later = (date.today() + timedelta(days=3)).isoformat()
    for data, label in (
            (form(anna, "0"), "amount 0"), (form(anna, "-5"), "a negative amount"),
            (form(anna, "1.005"), "three decimals"), (form(anna, "abc"), "an amount that is no number"),
            (form(anna, "NaN"), "the amount NaN"), (form(anna, "99999999999"), "a too large amount"),
            (form(ben), "a payment to oneself"), (form(dora), "a receiver outside the trip"),
            (form(anna, payment_date=later), "a date in the future"),
            (form(anna, payment_date="2026-02-30"), "a date that does not exist"),
            (form(anna, method="crypto"), "an unknown method"),
            (form(anna, currency_code="XXX"), "an unknown currency"),
            (form(anna, note="x" * 256), "a note of 256 characters")):
        r = ben.post(page + "/new", data)
        check(r.status_code == 400 and "is-invalid" in text(r) and count() == 0,
              f"{label} is refused next to its field, nothing is saved")
    check('value="77.70"' in text(ben.post(page + "/new", form(anna, "77.70", method="crypto"))),
          "a refused form keeps what the user typed")

    # -- FR-23 CREATE and the notification --------------------------------------
    r = ben.post(page + "/new", form(anna, "40", note="cash \x00 at the <b>station</b>"))
    pid = newest()
    check(r.status_code in (302, 303) and count() == 1 and payment(pid, "status") == "pending",
          "Ben records 40 EUR to Anna; it starts as pending")
    check("\x00" not in (payment(pid, "note") or "\x00"), "a NUL character in the note is dropped, no error 500")
    check("<b>station" not in anna.get(page).get_data(as_text=True), "HTML in a note is shown as text")
    check(anna.unread("payment_to_confirm") == 1, "Anna got one notification in the same transaction")
    check(balances()[ben.id] == -100, "a pending payment does not change the balance")
    shown = text(ben.get(page))
    check("already sent" in shown and f"to={anna.id}&amount=60.00" in shown,
          "Q-02 shows the 40 EUR that wait for confirmation and offers only the remaining 60")

    ben.post(page + "/new", form(anna, "1000", currency_code="TRY"))
    tpid = newest()
    rate = db("SELECT ROUND(t.rate_to_try / e.rate_to_try, 6) FROM currencies t, currencies e "
              "WHERE t.currency_code = 'TRY' AND e.currency_code = 'EUR'")
    check(payment(tpid, "exchange_rate") == rate, "a TRY payment stores today's rate to EUR (NFR-10)")

    # -- FR-24 UPDATE / DELETE while pending ------------------------------------
    check(cem.get(f"/payments/{pid}/edit").status_code == 404, "another member cannot open the payment (404)")
    check(anna.post(f"/payments/{tpid}/withdraw").status_code in (302, 303) and payment(tpid, "1") is None,
          "Anna withdraws a pending payment as an organizer")
    check(ben.unread("payment_status") == 1, "Ben is told that his payment was withdrawn")
    r = ben.post(f"/payments/{pid}/edit", form(anna, "0"))
    check(r.status_code == 400 and payment(pid, "amount") == 40, "an invalid edit changes nothing")

    # The receiver answers what they saw, not what the payer made of it meanwhile.
    old_page = text(anna.get(page))
    ben.post(f"/payments/{pid}/edit", form(anna, "60"))
    check(payment(pid, "amount") == 60 and payment(pid, "updated_at") > payment(pid, "created_at"),
          "Ben corrects the pending payment to 60 EUR, updated_at keeps the moment (NFR-10)")
    r = anna.post(f"/payments/{pid}/confirm", answer_form(old_page, pid, "confirm"), follow=True)
    check(payment(pid, "status") == "pending" and "changed" in text(r),
          "Confirm on an old page (40 EUR) does not confirm the changed payment (60 EUR)")

    # -- FR-23 confirm / reject ---------------------------------------------------
    for odd in ("", "abc", "NaN", "1e999999"):
        anna.post(f"/payments/{pid}/confirm", {"seen_amount": odd, "seen_currency": "EUR"})
    check(payment(pid, "status") == "pending", "an answer with a damaged amount changes nothing")
    check(ben.post(f"/payments/{pid}/confirm").status_code == 403 and payment(pid, "status") == "pending",
          "the payer cannot confirm their own payment (403)")
    check(cem.post(f"/payments/{pid}/confirm").status_code == 404, "another member cannot confirm it (404)")
    before = ben.unread("payment_status")
    fields = answer_form(text(anna.get(page)), pid, "confirm")
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda _: anna.post(f"/payments/{pid}/confirm", fields), range(4)))
    check(payment(pid, "status") == "confirmed"
          and payment(pid, "responded_at") > payment(pid, "updated_at"),
          "Anna confirms the payment")
    check(ben.unread("payment_status") == before + 1, "four clicks at the same time notify Ben only once")
    b = balances()
    check((b[anna.id], b[ben.id]) == (140, -40) and sum(b.values()) == 0,
          "the confirmed payment changes both balances, the sum stays 0")
    ben.post(f"/payments/{pid}/edit", form(anna, "1"))
    ben.post(f"/payments/{pid}/withdraw")
    check(payment(pid, "amount") == 60, "a confirmed payment can no longer be edited or withdrawn")

    cem.post(page + "/new", form(anna, "100"))
    rpid = newest()
    anna.post(f"/payments/{rpid}/reject", answer_form(text(anna.get("/payments/")), rpid, "reject"))
    check(payment(rpid, "status") == "rejected" and balances()[cem.id] == -100,
          "a rejected payment stays in the history and changes no balance")
    r = anna.post(f"/payments/{rpid}/confirm", {"next": "https://evil.example/"})
    check(r.headers.get("Location", "").startswith("/payments/"), "the next field cannot redirect to another site")

    # -- FR-25 reminder -----------------------------------------------------------
    cem.post(page + "/new", form(anna, "100"))
    wpid = newest()
    waiting = anna.unread("payment_to_confirm")
    cem.post(f"/payments/{wpid}/remind")
    check(anna.unread("payment_to_confirm") == waiting, "no reminder before 3 days")
    db("UPDATE payments SET created_at = created_at - INTERVAL '4 days' WHERE payment_id = %s", (wpid,))
    db("UPDATE notifications SET created_at = created_at - INTERVAL '4 days' WHERE user_id = %s", (anna.id,))
    cem.post(f"/payments/{wpid}/remind")
    cem.post(f"/payments/{wpid}/remind")
    check(anna.unread("payment_to_confirm") == waiting + 1, "after 3 days one reminder, not two on the same day")
    check(ben.post(f"/payments/{wpid}/remind").status_code == 404, "only the payer can send the reminder")

    # -- Q-12: My money -------------------------------------------------------------
    total = db("SELECT ROUND(-100 * e.rate_to_try / p.rate_to_try, 2) FROM currencies e, currencies p, users u "
               "WHERE e.currency_code = 'EUR' AND p.currency_code = u.preferred_currency AND u.user_id = %s",
               (cem.id,))
    check(f"{Decimal(total):+,.2f}" in text(cem.get("/payments/")),
          "Q-12: My money shows the balance in the preferred currency")

    # -- the date of the trip counts, not only the date of the server ------------------
    from app.payments import routes
    ahead = {"today": date.today() + timedelta(days=1)}
    check(routes._latest_day(ahead) == ahead["today"]
          and routes._latest_day({"today": date.today() - timedelta(days=1)}) == date.today(),
          "a payment can be dated today at the trip or today at home, whichever is later")

    # -- concurrency: the trip changes while a payment is written --------------------
    def meanwhile(change, params, request):
        """Run request() while another transaction has changed the trip but not committed yet."""
        other = connect()
        try:
            with other.cursor() as cur, ThreadPoolExecutor(1) as pool:
                cur.execute("SELECT 1 FROM trips WHERE trip_id = %s FOR UPDATE", (tid,))
                cur.execute(change, params)
                answer = pool.submit(request)
                time.sleep(0.7)                      # the request now waits for the lock
                other.commit()
                return answer.result(timeout=20)
        finally:
            other.close()

    n = count()
    r = meanwhile("DELETE FROM trip_members WHERE trip_id = %s AND user_id = %s", (tid, cem.id),
                  lambda: ben.post(page + "/new", form(cem, "5")))
    check(r.status_code == 400 and count() == n,
          "no payment is recorded to a member who leaves at the same moment")
    db("INSERT INTO trip_members (trip_id, user_id) VALUES (%s, %s)", (tid, cem.id))

    fields = answer_form(text(anna.get(page)), wpid, "confirm")
    meanwhile("UPDATE trips SET status = 'archived', archived_at = now() WHERE trip_id = %s", (tid,),
              lambda: anna.post(f"/payments/{wpid}/confirm", fields))
    check(payment(wpid, "status") == "pending", "no payment is confirmed in a trip archived at the same moment")
    ben.post(page + "/new", form(anna, "5"))
    cem.post(f"/payments/{wpid}/withdraw")
    check(count() == n, "an archived trip is read-only: no new payment, no withdrawal")
    check("archived" in text(ben.get(page)) and ben.get(page).status_code == 200,
          "the balances of an archived trip can still be read")
    db("UPDATE trips SET status = 'active', archived_at = NULL WHERE trip_id = %s", (tid,))

    # -- notifications: read, update, delete -------------------------------------------
    nid = db("SELECT MAX(notification_id) FROM notifications WHERE user_id = %s", (anna.id,))
    check(ben.post(f"/notifications/{nid}/open").status_code == 404
          and not db("SELECT is_read FROM notifications WHERE notification_id = %s", (nid,)),
          "nobody can open the notification of someone else")
    ben.post(f"/notifications/{nid}/delete")
    check(db("SELECT COUNT(*) FROM notifications WHERE notification_id = %s", (nid,)) == 1,
          "nobody can delete the notification of someone else")
    r = anna.post(f"/notifications/{nid}/open")
    check("/payments/" in r.headers.get("Location", "")
          and db("SELECT is_read FROM notifications WHERE notification_id = %s", (nid,)),
          "opening a notification marks it read and leads to the payments")
    anna.post(f"/notifications/{nid}/delete")
    check(db("SELECT COUNT(*) FROM notifications WHERE notification_id = %s", (nid,)) == 0,
          "Anna deletes one notification")
    db("INSERT INTO notifications (user_id, notif_type, message) "
       "SELECT %s, 'expense_added', 'E2E message ' || g FROM generate_series(1, 30) g", (anna.id,))
    first = text(anna.get("/notifications/?type=expense_added"))
    check(first.count("E2E message") == 25 and "page=2" in first, "the inbox shows 25 notifications per page")
    check(text(anna.get("/notifications/?type=expense_added&page=2")).count("E2E message") == 5,
          "the second page shows the remaining 5")
    for q in ("page=0", "page=-1", "page=abc", "page=999", "page=" + "9" * 30, "type=bogus", "unread=1"):
        r = anna.c.get("/notifications/?" + q, follow_redirects=True)
        check(r.status_code == 200, f"inbox with ?{q[:20]} answers 200")
    anna.post("/notifications/read-all")
    unread = db("SELECT COUNT(*) FROM notifications WHERE user_id = %s AND NOT is_read", (anna.id,))
    check(unread == 0 and ben.unread("payment_status") > 0, "mark all as read changes only Anna's notifications")
    anna.post("/notifications/clear-read")
    check(db("SELECT COUNT(*) FROM notifications WHERE user_id = %s", (anna.id,)) == 0
          and db("SELECT COUNT(*) FROM notifications WHERE user_id = %s", (ben.id,)) > 0,
          "delete read removes only Anna's notifications")


def clean_up():
    """Delete everything the test created (payments first: they RESTRICT the trip)."""
    trips = "(SELECT trip_id FROM trips WHERE name = %s AND created_by IN " \
            "(SELECT user_id FROM users WHERE email LIKE %s))"
    args = (TRIP_NAME, MAIL % "%")
    for table in ("payments", "expenses", "trips"):
        db(f"DELETE FROM {table} WHERE trip_id IN {trips}", args)
    db("DELETE FROM users WHERE email LIKE %s", (MAIL % "%",))


if __name__ == "__main__":
    tables = ("users", "trips", "expenses", "expense_shares", "payments", "notifications")
    clean_up()                                       # leftovers of an interrupted run
    rows = {t: db(f"SELECT COUNT(*) FROM {t}") for t in tables}
    try:
        run()
    finally:
        clean_up()
    check(rows == {t: db(f"SELECT COUNT(*) FROM {t}") for t in tables}, "the database is left as it was")
    print(f"\n{len(failures)} check(s) failed" if failures else "\nAll checks passed.")
    sys.exit(1 if failures else 0)
