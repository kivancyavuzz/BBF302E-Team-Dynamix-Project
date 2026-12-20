"""End-to-end test of the trips module (FR-06 - FR-10, Q-08, Q-09).

Drives the real Flask application through its routes, as a user would with
the browser, and checks the database after every step. It needs the seed data
(sql/schema.sql, then sql/data/01 - 05) and the database settings of .env:

    python tests/trips_e2e.py

The test creates its own trip ("E2E ...") and deletes it at the end, so the
database is left as it was. Exit code 0 means every check passed.
"""

import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

import psycopg2

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import create_app  # noqa: E402
from app.config import Config  # noqa: E402
from app.auth.csrf import FIELD as CSRF_FIELD, SESSION_KEY as CSRF_KEY  # noqa: E402

app = create_app()
conn = psycopg2.connect(host=Config.DB_HOST, port=Config.DB_PORT, dbname=Config.DB_NAME,
                        user=Config.DB_USER, password=Config.DB_PASSWORD)
conn.autocommit = True
failures = []

DEMO = ("demo@teamdynamix.test", "Demo123!")
SEED_PASSWORD = "Password123!"
MONEY_TRIP = 19          # seed trip with expenses; the demo user's balance is not zero
OTHER_TRIP = 1           # seed trip the demo user is not a member of
PLAN_TRIP = 27           # seed trip the demo user organizes, with activities and no money


def db(sql, params=()):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    return row[0] if row else None


def check(ok, label):
    print(("PASS  " if ok else "FAIL  ") + label)
    if not ok:
        failures.append(label)


class User:
    """A logged-in browser session."""

    def __init__(self, email, password):
        self.c = app.test_client()
        self.c.get("/auth/login")                    # like a browser: the form brings the CSRF token
        r = self.c.post("/auth/login", data={"email": email, "password": password,
                                              CSRF_FIELD: self.token()})
        assert r.status_code in (302, 303), f"login failed for {email}"

    def token(self):
        """The CSRF token of this session, as the hidden field of every form sends it."""
        if not self._has_token():
            self.c.get("/auth/login")                # any page with a form creates the token
        with self.c.session_transaction() as s:
            return s.get(CSRF_KEY, "")

    def _has_token(self):
        with self.c.session_transaction() as s:
            return bool(s.get(CSRF_KEY))

    def get(self, path):
        return self.c.get(path)

    def post(self, path, data=None, follow=False):
        return self.c.post(path, data=dict(data or {}, **{CSRF_FIELD: self.token()}),
                           follow_redirects=follow)


def text(r):
    return r.get_data(as_text=True)


def redirected(r):
    return r.status_code in (302, 303)


def stops(trip_id):
    return db("SELECT string_agg(city || stop_order, ',' ORDER BY stop_order) "
              "FROM trip_destinations WHERE trip_id = %s", (trip_id,))


def role(trip_id, user_id):
    return db("SELECT member_role FROM trip_members WHERE trip_id = %s AND user_id = %s",
              (trip_id, user_id))


def run():
    anon = app.test_client().get("/trips/")
    check(redirected(anon) and "/auth/login" in anon.headers["Location"],
          "a visitor who is not logged in is sent to the login page")

    demo = User(*DEMO)
    demo_id = db("SELECT user_id FROM users WHERE email = %s", (DEMO[0],))

    # -- FR-07 / Q-08: list and filters
    for q in ("", "?city=%25", "?phase=bogus", "?from=2026-13-40", "?phase=ongoing",
              "?phase=past&from=2026-11-01&to=2026-12-31"):
        check(demo.get("/trips/" + q).status_code == 200, f"trip list {q or '(no filter)'} answers 200")
    check("Berlin Christmas" not in text(demo.get("/trips/?city=%25")),
          "a '%' in the city filter is matched literally")
    r = text(demo.get("/trips/?city=paris"))
    check("Paris Museum" in r and "Berlin Christmas" not in r, "the city filter ignores case")

    # -- FR-06: create, with validation
    r = demo.post("/trips/new", {"name": "", "start_date": "", "end_date": "", "base_currency": ""})
    check(r.status_code == 400 and "Give the trip a name" in text(r), "an empty trip form is refused")
    r = demo.post("/trips/new", {"name": "E2E", "start_date": "2027-05-10", "end_date": "2027-05-01",
                                 "base_currency": "EUR"})
    check(r.status_code == 400 and "cannot end before" in text(r), "a trip ending before it starts is refused")
    r = demo.post("/trips/new", {"name": "E2E", "start_date": "2027-05-01", "end_date": "2027-05-03",
                                 "base_currency": "XXX"})
    check(r.status_code == 400, "an unknown currency is refused")
    r = demo.post("/trips/new", {"name": "N" * 101, "start_date": "2027-05-01",
                                 "end_date": "2027-05-03", "base_currency": "EUR"})
    check(r.status_code == 400 and "100 characters" in text(r), "a name over 100 characters is refused")
    r = demo.post("/trips/new", {"name": "E2E", "start_date": "2027-05-01", "end_date": "2027-05-03",
                                 "base_currency": "TRYX"})
    check(r.status_code == 400, "a currency code that is too long is refused, not a server error")
    r = demo.post("/trips/new", {"name": "E2E\x00", "start_date": "2027-05-01", "end_date": "x",
                                 "base_currency": "EUR"})
    check(r.status_code == 400, "a NUL character in a field is no server error")
    check(demo.get("/trips/?city=a%00b").status_code == 200, "a NUL character in the filter is no server error")
    r = demo.post("/trips/new", {"name": "E2E Rome Trip", "description": "end-to-end test",
                                 "start_date": "2027-05-01", "end_date": "2027-05-08",
                                 "base_currency": "EUR"})
    check(redirected(r), "a valid trip is created")
    tid = int(re.search(r"/trips/(\d+)", r.headers["Location"]).group(1))
    check(role(tid, demo_id) == "organizer", "the creator becomes the first organizer")

    try:
        trip_steps(demo, demo_id, tid)
    finally:
        db("DELETE FROM trips WHERE trip_id = %s RETURNING trip_id", (tid,))


def trip_steps(demo, demo_id, tid):
    # -- FR-08: stops
    def add_stop(city, tz, arrival, departure):
        return demo.post(f"/trips/{tid}/stops", {"city": city, "country": "Italy", "timezone": tz,
                                                 "arrival_date": arrival, "departure_date": departure})

    for city, a, d in (("Rome", "2027-05-01", "2027-05-04"), ("Florence", "2027-05-04", "2027-05-06"),
                       ("Venice", "2027-05-06", "2027-05-08")):
        check(redirected(add_stop(city, "Europe/Rome", a, d)), f"stop {city} is added")
    r = add_stop("Bad", "GMT+3", "2027-05-02", "2027-05-03")
    check(r.status_code == 400 and "Unknown time zone" in text(r), "an offset like GMT+3 is refused as a time zone")
    r = add_stop("Out", "Europe/Rome", "2027-04-20", "2027-05-02")
    check(r.status_code == 400 and "inside the trip" in text(r), "a stop outside the trip's dates is refused")
    r = add_stop("Back", "Europe/Rome", "2027-05-05", "2027-05-03")
    check(r.status_code == 400 and "before arrival" in text(r), "a departure before the arrival is refused")
    r = add_stop("Bad", "Etc/GMT+3", "2027-05-02", "2027-05-03")
    check(r.status_code == 400, "Etc/GMT+3 is refused (an offset with an inverted sign)")
    r = add_stop("Bad", "Europe/" + "x" * 70, "2027-05-02", "2027-05-03")
    check(r.status_code == 400, "a time zone over 64 characters is refused, not a server error")
    r = add_stop("L'Aquila');alert(1);('", "Europe/Rome", "2027-05-08", "2027-05-08")
    page = text(demo.get(f"/trips/{tid}"))
    check(redirected(r) and "onsubmit" not in page and "data-confirm=\"Remove L&#39;Aquila&#39;);alert(1)" in page,
          "a city with quotes is shown escaped and never runs as script")
    quoted = db("SELECT destination_id FROM trip_destinations WHERE trip_id = %s AND city LIKE 'L''Aquila%%'", (tid,))
    demo.post(f"/trips/{tid}/stops/{quoted}/delete")
    check(stops(tid) == "Rome1,Florence2,Venice3", "stops are numbered in the order they were added")
    venice = db("SELECT destination_id FROM trip_destinations WHERE trip_id = %s AND city = 'Venice'", (tid,))
    demo.post(f"/trips/{tid}/stops/{venice}/move", {"direction": "up"})
    check(stops(tid) == "Rome1,Venice2,Florence3", "moving a stop up swaps it with the one before")
    r = demo.post(f"/trips/{tid}/stops/{venice}/edit", {"city": "Venezia", "country": "Italy",
                  "timezone": "Europe/Rome", "arrival_date": "2027-05-06", "departure_date": "2027-05-08"})
    check(redirected(r) and "Venezia" in stops(tid), "a stop is edited")
    rome = db("SELECT destination_id FROM trip_destinations WHERE trip_id = %s AND city = 'Rome'", (tid,))
    demo.post(f"/trips/{tid}/stops/{rome}/delete")
    check(stops(tid) == "Venezia1,Florence2", "deleting a stop closes the gap in the numbering")
    other_stop = db("SELECT MIN(destination_id) FROM trip_destinations WHERE trip_id = %s", (MONEY_TRIP,))
    check(demo.get(f"/trips/{tid}/stops/{other_stop}/edit").status_code == 404,
          "a stop of another trip cannot be opened through this trip")

    # -- FR-07: edit
    r = demo.post(f"/trips/{tid}/edit", {"name": "E2E Italy Trip", "start_date": "2027-05-05",
                                         "end_date": "2027-05-08", "base_currency": "EUR"})
    check(r.status_code == 400 and "1 stop would fall outside" in text(r),
          "new dates that would cut off a stop are refused")
    r = demo.post(f"/trips/{tid}/edit", {"name": "E2E Italy Trip", "start_date": "2027-05-01",
                                         "end_date": "2027-05-08", "base_currency": "XXX"})
    check(r.status_code == 400, "an unknown currency in the edit form is refused, not a server error")
    plan_end = db("SELECT end_date FROM trips WHERE trip_id = %s", (PLAN_TRIP,))
    plan_start = db("SELECT start_date FROM trips WHERE trip_id = %s", (PLAN_TRIP,))
    r = demo.post(f"/trips/{PLAN_TRIP}/edit", {"name": "Istanbul Food Tour", "start_date": str(plan_start),
                  "end_date": str(plan_start), "base_currency": "TRY"})
    check(r.status_code == 400 and "activit" in text(r)
          and db("SELECT end_date FROM trips WHERE trip_id = %s", (PLAN_TRIP,)) == plan_end,
          "new dates that would leave activities outside the trip are refused")
    money_currency = db("SELECT base_currency FROM trips WHERE trip_id = %s", (MONEY_TRIP,))
    t19 = {k: str(db(f"SELECT {k} FROM trips WHERE trip_id = %s", (MONEY_TRIP,)))
           for k in ("name", "start_date", "end_date")}
    r = demo.post(f"/trips/{MONEY_TRIP}/edit", dict(t19, base_currency="JPY"))
    check(r.status_code == 400 and db("SELECT base_currency FROM trips WHERE trip_id = %s",
                                      (MONEY_TRIP,)) == money_currency,
          "the base currency of a trip with expenses cannot change")
    r = demo.post(f"/trips/{tid}/edit", {"name": "E2E Italy Trip", "start_date": "2027-05-01",
                                         "end_date": "2027-05-09", "base_currency": "EUR"})
    check(redirected(r) and db("SELECT name FROM trips WHERE trip_id = %s", (tid,)) == "E2E Italy Trip",
          "the trip is edited")

    sessions = [User(*DEMO) for _ in range(6)]
    with ThreadPoolExecutor(len(sessions)) as pool:
        codes = list(pool.map(lambda s: s.post(f"/trips/{tid}/stops", {
            "city": "Parallel", "country": "Italy", "timezone": "Europe/Rome",
            "arrival_date": "2027-05-09", "departure_date": "2027-05-09"}).status_code, sessions))
    check(all(c in (302, 303) for c in codes) and stops(tid).count("Parallel") == 6,
          f"six stops added at the same moment all succeed with distinct numbers ({codes})")
    db("DELETE FROM trip_destinations WHERE trip_id = %s AND city = 'Parallel' RETURNING 1", (tid,))

    # -- FR-09: invitations
    def invite(email):
        return demo.post(f"/trips/{tid}/invitations", {"email": email})

    emails = {i: db("SELECT email FROM users WHERE user_id = %s", (i,)) for i in (4, 5, 6, 77)}
    check(invite("nobody@example.com").status_code == 400, "an unknown e-mail cannot be invited")
    check(invite(DEMO[0]).status_code == 400, "the organizer cannot invite themselves")
    check(invite(emails[77]).status_code == 400, "a deactivated account cannot be invited")
    check(redirected(invite(emails[4].upper())), "an invitation is sent (e-mail case does not matter)")
    check(db("SELECT COUNT(*) FROM notifications WHERE user_id = 4 AND trip_id = %s", (tid,)) == 1,
          "the invited user gets a notification")
    r = invite(emails[4])
    check(r.status_code == 400 and "pending" in text(r), "a second pending invitation is refused")
    invite(emails[5])
    invite(emails[6])
    inv = {i: db("SELECT MAX(invitation_id) FROM trip_invitations WHERE trip_id = %s "
                 "AND invited_user_id = %s", (tid, i)) for i in (4, 5, 6)}
    demo.post(f"/trips/{tid}/invitations/{inv[6]}/cancel")
    check(db("SELECT status FROM trip_invitations WHERE invitation_id = %s", (inv[6],)) == "cancelled",
          "a pending invitation is cancelled")

    u4, u5 = User(emails[4], SEED_PASSWORD), User(emails[5], SEED_PASSWORD)
    check(u4.get(f"/trips/{tid}").status_code == 404, "a non-member cannot open the trip (404)")
    check("E2E Italy Trip" in text(u4.get("/trips/invitations")), "the invitation is on the invitee's page")
    u5.post(f"/trips/invitations/{inv[4]}/accept")
    check(role(tid, 5) is None, "somebody else's invitation cannot be accepted")
    u4.post(f"/trips/invitations/{inv[4]}/accept")
    check(role(tid, 4) == "member", "accepting an invitation adds the member")
    check("no longer open" in text(u4.post(f"/trips/invitations/{inv[4]}/accept", follow=True)),
          "a second click on accept adds nobody")
    u5.post(f"/trips/invitations/{inv[5]}/decline")
    check(db("SELECT status FROM trip_invitations WHERE invitation_id = %s", (inv[5],)) == "declined",
          "an invitation is declined")
    check(db("SELECT COUNT(*) FROM notifications WHERE user_id = %s AND trip_id = %s", (demo_id, tid)) == 2,
          "the inviter is notified of the answers")
    check(redirected(invite(emails[5])), "a user who declined can be invited again")

    # -- authorization of a plain member
    r = text(u4.get(f"/trips/{tid}"))
    check("Edit trip" not in r and "Leave trip" in r, "a member sees the trip without organizer actions")
    check(u4.get(f"/trips/{tid}/edit").status_code == 403, "a member cannot open the edit form (403)")
    for path, data in ((f"/trips/{tid}/archive", {}), (f"/trips/{tid}/delete", {}),
                       (f"/trips/{tid}/stops", {"city": "X"}), (f"/trips/{tid}/invitations", {"email": "x"}),
                       (f"/trips/{tid}/members/{demo_id}/role", {"role": "member"}),
                       (f"/trips/{tid}/members/{demo_id}/remove", {})):
        check(u4.post(path, data).status_code == 403, f"a member cannot POST {path.split(str(tid))[1]} (403)")

    # -- FR-10: roles, leaving, removing (Q-09)
    r = demo.post(f"/trips/{tid}/members/6/role", {"role": "organizer"}, follow=True)
    check("not a member" in text(r), "a role change for a non-member says so")
    r = demo.post(f"/trips/{tid}/members/{demo_id}/role", {"role": "member"}, follow=True)
    check("at least one organizer" in text(r) and role(tid, demo_id) == "organizer",
          "the only organizer cannot step down")
    check("only organizer cannot leave" in text(demo.post(f"/trips/{tid}/leave", follow=True)),
          "the only organizer cannot leave (Q-09)")
    demo.post(f"/trips/{tid}/members/4/role", {"role": "organizer"})
    check(role(tid, 4) == "organizer", "a member is made organizer")
    demo.post(f"/trips/{tid}/members/4/role", {"role": "member"})
    check(role(tid, 4) == "member", "an organizer is made member again")
    pay = db("INSERT INTO payments (trip_id, payer_id, receiver_id, amount, currency_code, exchange_rate, "
             "payment_date, method) VALUES (%s, 4, %s, 10, 'EUR', 1, '2027-05-02', 'cash') "
             "RETURNING payment_id", (tid, demo_id))
    r = u4.post(f"/trips/{tid}/leave", follow=True)
    check("waiting for confirmation" in text(r) and role(tid, 4) == "member",
          "a member with an unanswered payment cannot leave")
    db("DELETE FROM payments WHERE payment_id = %s RETURNING 1", (pay,))
    u4.post(f"/trips/{tid}/leave")
    check(role(tid, 4) is None, "a member with a zero balance leaves the trip")
    r = text(u4.get("/trips/invitations"))
    check("no longer a member" in r and f'href="/trips/{tid}"' not in r,
          "a trip the user left is no longer linked from their invitations")
    new5 = db("SELECT MAX(invitation_id) FROM trip_invitations WHERE trip_id = %s AND invited_user_id = 5", (tid,))
    u5.post(f"/trips/invitations/{new5}/accept")
    demo.post(f"/trips/{tid}/members/5/remove")
    check(role(tid, 5) is None, "an organizer removes a member with a zero balance")
    r = demo.post(f"/trips/{MONEY_TRIP}/leave", follow=True)
    check("open balance" in text(r) and role(MONEY_TRIP, demo_id) is not None,
          "a member with an open balance cannot leave")

    # -- trips of others
    check(demo.get(f"/trips/{OTHER_TRIP}").status_code == 404, "a trip of others answers 404")
    check(demo.post(f"/trips/{OTHER_TRIP}/archive").status_code == 404, "a trip of others cannot be archived")
    check(demo.get("/trips/999999").status_code == 404, "an unknown trip answers 404")

    # -- FR-07: delete is refused with money, archive makes the trip read-only
    r = demo.post(f"/trips/{MONEY_TRIP}/delete", follow=True)
    check("cannot be deleted" in text(r) and db("SELECT COUNT(*) FROM trips WHERE trip_id = %s", (MONEY_TRIP,)) == 1,
          "a trip with expenses cannot be deleted (ON DELETE RESTRICT)")
    invite(emails[6])
    open_inv = db("SELECT MAX(invitation_id) FROM trip_invitations WHERE trip_id = %s "
                  "AND invited_user_id = 6", (tid,))
    demo.post(f"/trips/{tid}/archive")
    check(db("SELECT status FROM trips WHERE trip_id = %s", (tid,)) == "archived", "the trip is archived")
    check(db("SELECT status FROM trip_invitations WHERE invitation_id = %s", (open_inv,)) == "cancelled",
          "archiving cancels the open invitations")
    demo.post(f"/trips/{tid}/edit", {"name": "Changed", "start_date": "2027-05-01",
                                     "end_date": "2027-05-09", "base_currency": "EUR"})
    check(db("SELECT name FROM trips WHERE trip_id = %s", (tid,)) == "E2E Italy Trip",
          "an archived trip cannot be edited")
    add_stop("Milan", "Europe/Rome", "2027-05-02", "2027-05-03")
    check("Milan" not in stops(tid), "an archived trip gets no new stop")
    demo.post(f"/trips/{tid}/delete")
    check(db("SELECT COUNT(*) FROM trips WHERE trip_id = %s", (tid,)) == 0,
          "a trip without money is deleted")
    check(db("SELECT COUNT(*) FROM trip_invitations WHERE trip_id = %s", (tid,)) == 0,
          "deleting the trip removed its invitations (CASCADE)")

    for path in ("/trips/", "/trips/new", "/trips/invitations", f"/trips/{MONEY_TRIP}"):
        check(demo.get(path).status_code == 200, f"GET {path} answers 200")


if __name__ == "__main__":
    run()
    print(f"\n{len(failures)} check(s) failed" if failures else "\nAll checks passed.")
    sys.exit(1 if failures else 0)
