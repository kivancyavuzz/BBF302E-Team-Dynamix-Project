"""End-to-end test of the activities module (FR-11 - FR-15, Q-05 - Q-07, NFR-06).

Drives the real Flask application through its routes, as a user would with
the browser, and checks the database after every step. It needs the seed data
(sql/schema.sql, then sql/data/01 - 05) and the database settings of .env:

    python tests/activities_e2e.py

The test adds its own activities, reservations and one expense to the seed trip
Istanbul Food Tour and removes them at the end, so the database is left as it
was. Exit code 0 means every check passed.
"""

import os
import re
import sys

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
TRIP = 27            # Istanbul Food Tour, 12 - 15 Mar 2027: the demo user is an organizer
MEMBER_TRIP = 18     # a trip where the demo user is an ordinary member
TAG = "E2E "         # every row the test creates starts with this, for the clean-up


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
        self.c.get("/auth/login")
        r = self.c.post("/auth/login", data={"email": email, "password": password,
                                              CSRF_FIELD: self.token()})
        assert r.status_code in (302, 303), f"login failed for {email}"

    def token(self):
        with self.c.session_transaction() as s:
            if s.get(CSRF_KEY):
                return s[CSRF_KEY]
        self.c.get("/auth/login")
        with self.c.session_transaction() as s:
            return s.get(CSRF_KEY, "")

    def get(self, path):
        return self.c.get(path)

    def post(self, path, data=None, follow=False):
        return self.c.post(path, data=dict(data or {}, **{CSRF_FIELD: self.token()}),
                           follow_redirects=follow)


def text(r):
    return r.get_data(as_text=True)


def redirected(r):
    return r.status_code in (302, 303)


def activity(title, day="2027-03-13", start="17:00", end="19:00", **extra):
    return {"title": title, "type_id": str(db("SELECT MIN(activity_type_id) FROM activity_types "
                                              "WHERE is_active")),
            "activity_date": day, "start_time": start, "end_time": end, **extra}


def reservation(provider, start, end, cost, **extra):
    return {"reservation_type": "ticket", "provider": provider, "start_datetime": start,
            "end_datetime": end, "cost": cost, "currency_code": "TRY", "status": "pending", **extra}


SNAPSHOT = """SELECT (SELECT COUNT(*) FROM activities), (SELECT COUNT(*) FROM activity_participants),
                     (SELECT COUNT(*) FROM reservations), (SELECT COUNT(*) FROM expenses),
                     (SELECT COUNT(*) FROM expense_shares), (SELECT COUNT(*) FROM notifications)"""


def snapshot():
    with conn.cursor() as cur:
        cur.execute(SNAPSHOT)
        return cur.fetchone()


def clean_up(started_at):
    """Remove every row the test made; seed rows are never touched."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM expenses WHERE reservation_id IN "
                    "(SELECT reservation_id FROM reservations WHERE provider LIKE %s) "
                    "OR description LIKE %s", (TAG + "%", "%" + TAG + "%"))
        cur.execute("DELETE FROM reservations WHERE provider LIKE %s", (TAG + "%",))
        cur.execute("DELETE FROM activities WHERE title LIKE %s", (TAG + "%",))
        cur.execute("DELETE FROM notifications WHERE created_at >= %s", (started_at,))


def run():
    started_at = db("SELECT clock_timestamp()")
    before = snapshot()
    try:
        steps()
    finally:
        clean_up(started_at)
    check(snapshot() == before, "the database is left as it was")


def steps():
    anon = app.test_client().get(f"/activities/trip/{TRIP}")
    check(redirected(anon) and "/auth/login" in anon.headers["Location"],
          "a visitor who is not logged in is sent to the login page")

    demo = User(*DEMO)
    member_email = db("SELECT u.email FROM trip_members m JOIN users u USING (user_id) "
                      "WHERE m.trip_id = %s AND m.member_role = 'member' AND u.is_active "
                      "ORDER BY u.user_id LIMIT 1", (TRIP,))
    member = User(member_email, SEED_PASSWORD)
    member_id = db("SELECT user_id FROM users WHERE email = %s", (member_email,))
    outsider_email = db("SELECT u.email FROM users u WHERE u.is_active AND u.user_id > 3 AND NOT EXISTS "
                        "(SELECT 1 FROM trip_members m WHERE m.trip_id = %s AND m.user_id = u.user_id) "
                        "ORDER BY u.user_id LIMIT 1", (TRIP,))
    outsider = User(outsider_email, SEED_PASSWORD)

    # -- pages and who may see them
    for path in (f"/activities/trip/{TRIP}", f"/activities/trip/{TRIP}/plan",
                 f"/activities/trip/{TRIP}/reservations", f"/activities/trip/{TRIP}/new",
                 f"/activities/trip/{TRIP}/reservations/new"):
        check(demo.get(path).status_code == 200, f"GET {path} answers 200")
    for path in (f"/activities/trip/{TRIP}", f"/activities/trip/{TRIP}/plan",
                 f"/activities/trip/{TRIP}/reservations"):
        check(outsider.get(path).status_code == 404, f"a user outside the trip gets 404 on {path}")

    # -- FR-11: create, with validation
    r = demo.post(f"/activities/trip/{TRIP}/new", activity("", start="", end=""))
    check(r.status_code == 400, "an activity without a title is refused")
    r = demo.post(f"/activities/trip/{TRIP}/new", activity(TAG + "Cruise", start="19:00", end="18:00"))
    check(r.status_code == 400 and "The end time must be after the start time" in text(r),
          "an activity that ends before it starts is refused, with the error at the field")
    r = demo.post(f"/activities/trip/{TRIP}/new", activity(TAG + "Cruise", day="2027-04-01"))
    check(r.status_code == 400 and "within the trip" in text(r), "a day outside the trip is refused")
    r = demo.post(f"/activities/trip/{TRIP}/new", activity(TAG + "Cruise", est_cost="-1"))
    check(r.status_code == 400, "a negative cost is refused")
    r = demo.post(f"/activities/trip/{TRIP}/new", activity(TAG + "Nul\x00 test", notes="a\x00b"))
    check(redirected(r) and db("SELECT COUNT(*) FROM activities WHERE title = %s AND notes = 'ab'",
                               (TAG + "Nul test",)) == 1,
          "a NUL character in a field is dropped, no error 500")
    r = demo.post(f"/activities/trip/{TRIP}/reservations/new",
                  reservation(TAG + "Nul\x00", "2027-03-13T10:00", "2027-03-13T11:00", "10"))
    check(redirected(r), "a NUL character in a reservation field is dropped, no error 500")
    huge = "9" * 20
    r = demo.post(f"/activities/trip/{TRIP}/new", activity(TAG + "Huge", est_cost="1e50"))
    check(r.status_code == 400 and "too large" in text(r), "a cost of 1e50 is refused at the field, no error 500")
    r = demo.post(f"/activities/trip/{TRIP}/reservations/new",
                  reservation(TAG + "Huge", "2027-03-13T10:00", "2027-03-13T11:00", "1e50"))
    check(r.status_code == 400 and "too large" in text(r), "a reservation cost of 1e50 is refused, no error 500")
    check(all(demo.get(u).status_code < 500 for u in (
              f"/activities/trip/{TRIP}?page={huge}", f"/activities/trip/{TRIP}?type={huge}",
              f"/activities/trip/{TRIP}/reservations?page={huge}",
              f"/activities/trip/{TRIP}/reservations/new?activity={huge}",
              f"/activities/{huge}", f"/activities/reservations/{huge}/edit")),
          "numbers too large for an INTEGER in the address are no server error")
    r = demo.post(f"/activities/trip/{TRIP}/new", activity(TAG + "Huge type", type_id=huge))
    check(r.status_code == 400, "an activity type id too large for an INTEGER is refused")
    r = demo.post(f"/activities/trip/{TRIP}/new", activity(TAG + "Cruise", location="Eminönü pier",
                                                         est_cost="450"))
    check(redirected(r), "a valid activity is created")
    aid = int(re.search(r"/activities/(\d+)", r.headers["Location"]).group(1))
    check(db("SELECT status FROM activity_participants WHERE activity_id = %s AND user_id = 3", (aid,))
          == "going", "the creator is marked as going")
    check(demo.c.post(f"/activities/trip/{TRIP}/new", data=activity(TAG + "No token")).status_code == 400
          and db("SELECT COUNT(*) FROM activities WHERE title = %s", (TAG + "No token",)) == 0,
          "a form without the CSRF token is refused and writes nothing")

    # -- FR-12: answers with one upsert
    member.post(f"/activities/{aid}/participation", {"status": "maybe", "next": "list"})
    member.post(f"/activities/{aid}/participation", {"status": "going"})
    check(db("SELECT status FROM activity_participants WHERE activity_id = %s AND user_id = %s",
             (aid, member_id)) == "going", "a member's answer is added and then changed")
    member.post(f"/activities/{aid}/participation", {"status": "bogus"})
    check(db("SELECT status FROM activity_participants WHERE activity_id = %s AND user_id = %s",
             (aid, member_id)) == "going", "an unknown answer changes nothing")
    check(outsider.post(f"/activities/{aid}/participation", {"status": "going"}).status_code == 404,
          "a user outside the trip cannot answer")

    # -- FR-11: who may change it
    check(member.get(f"/activities/{aid}/edit").status_code == 403,
          "a member cannot edit another member's activity (403)")
    check(member.post(f"/activities/{aid}/delete").status_code == 403
          and db("SELECT COUNT(*) FROM activities WHERE activity_id = %s", (aid,)) == 1,
          "a member cannot delete another member's activity (403)")
    r = demo.post(f"/activities/{aid}/edit", activity(TAG + "Sunset cruise", start="17:30", end="19:30"))
    check(redirected(r) and db("SELECT title FROM activities WHERE activity_id = %s", (aid,))
          == TAG + "Sunset cruise", "the creator edits the activity")

    # -- FR-13 / Q-05: a clash in the plan
    r = demo.post(f"/activities/trip/{TRIP}/new", activity(TAG + "Spice bazaar", start="18:30", end="20:00"))
    check(redirected(r), "a second, overlapping activity is created")
    r = text(demo.get(f"/activities/trip/{TRIP}/plan"))
    check("Time clash" in r and TAG + "Spice bazaar" in r, "the plan warns about the overlap (Q-05)")

    # -- FR-14: reservations
    r = demo.post(f"/activities/trip/{TRIP}/reservations/new",
                  reservation(TAG + "X", "2027-03-13T17:30", "2027-03-13T16:00", "-5"))
    check(r.status_code == 400 and "end cannot be before" in text(r) and "0 or more" in text(r),
          "a reservation that ends before it starts and costs less than 0 is refused")
    other_activity = db("SELECT MIN(activity_id) FROM activities WHERE trip_id <> %s", (TRIP,))
    r = demo.post(f"/activities/trip/{TRIP}/reservations/new",
                  reservation(TAG + "Wrong trip", "2027-03-13T17:30", "2027-03-13T19:30", "100",
                              activity_id=str(other_activity)))
    check(r.status_code == 400 and db("SELECT COUNT(*) FROM reservations WHERE provider = %s",
                                      (TAG + "Wrong trip",)) == 0,
          "an activity of another trip cannot be linked")
    r = demo.post(f"/activities/trip/{TRIP}/reservations/new",
                  reservation(TAG + "Ferries", "2027-03-13T17:30", "2027-03-13T19:30", "1500",
                              activity_id=str(aid), address="Eminönü"))
    check(redirected(r), "a reservation linked to the activity is created")
    rid = db("SELECT reservation_id FROM reservations WHERE provider = %s", (TAG + "Ferries",))
    sent = db("SELECT COUNT(*) FROM notifications WHERE notif_type = 'reservation_status'")
    demo.post(f"/activities/reservations/{rid}/edit",
              reservation(TAG + "Ferries", "2027-03-13T17:30", "2027-03-13T19:30", "1500",
                          activity_id=str(aid), status="confirmed", confirmation_code="TY-123"))
    check(db("SELECT status FROM reservations WHERE reservation_id = %s", (rid,)) == "confirmed"
          and db("SELECT COUNT(*) FROM notifications WHERE notif_type = 'reservation_status'") > sent,
          "a status change is saved and the other members are notified")
    check(member.get(f"/activities/reservations/{rid}/edit").status_code == 403,
          "a member cannot edit another member's reservation (403)")

    # -- FR-15 / Q-07: upcoming, then turned into an expense once
    r = text(demo.get(f"/activities/trip/{TRIP}/reservations"))
    check("Waiting to become an expense" in r and TAG + "Ferries" in r,
          "Q-07 lists the reservation that has no expense yet")
    r = text(demo.get(f"/activities/trip/{TRIP}/reservations?when=upcoming"))
    check(TAG + "Ferries" in r, "the upcoming filter shows it")
    r = text(demo.get(f"/activities/trip/{TRIP}/reservations?when=past"))
    check("No reservation matches the filters" in r, "the past filter does not (the trip has not started)")
    check(demo.get(f"/activities/trip/{TRIP}/reservations?when=bogus&page=x").status_code == 200,
          "unknown filter values are ignored")
    r = demo.get(f"/activities/reservations/{rid}/expense")
    check(r.status_code == 200 and "Activities &amp; Tickets" in text(r),
          "the conversion form suggests the category of the reservation type")
    members = db("SELECT array_agg(m.user_id) FROM trip_members m JOIN users u USING (user_id) "
                 "WHERE m.trip_id = %s AND u.is_active", (TRIP,))
    form = {"category_id": str(db("SELECT category_id FROM expense_categories "
                                  "WHERE name = 'Activities & Tickets'")),
            "paid_by": "3", "participants": [str(m) for m in members]}
    r = demo.post(f"/activities/reservations/{rid}/expense", form)
    check(redirected(r) and "/expenses/" in r.headers["Location"], "the reservation is turned into an expense")
    eid = db("SELECT expense_id FROM expenses WHERE reservation_id = %s", (rid,))
    check(db("SELECT e.amount = SUM(s.share_amount) AND COUNT(*) = %s FROM expenses e "
             "JOIN expense_shares s USING (expense_id) WHERE e.expense_id = %s GROUP BY e.amount",
             (len(members), eid)), "the shares add up to the amount, one per member")
    r = demo.post(f"/activities/reservations/{rid}/expense", form, follow=True)
    check("already" in text(r) and db("SELECT COUNT(*) FROM expenses WHERE reservation_id = %s", (rid,)) == 1,
          "a second conversion is refused (UNIQUE expenses.reservation_id)")

    # -- NFR-06: 25 rows per page, filters kept in the page links
    with conn.cursor() as cur:
        cur.execute("INSERT INTO activities (trip_id, activity_type_id, created_by, title, activity_date, start_time) "
                    "SELECT %s, MIN(activity_type_id), 3, %s || g, DATE '2027-03-14', TIME '06:00' + g * INTERVAL '1 min' "
                    "FROM activity_types, generate_series(1, 30) g GROUP BY g", (TRIP, TAG + "Paging "))
    total = db("SELECT COUNT(*) FROM activities WHERE trip_id = %s", (TRIP,))
    r = text(demo.get(f"/activities/trip/{TRIP}"))
    check(f"{total} activities, page 1 of 2" in r, "the activity list shows 25 rows per page")
    r = text(demo.get(f"/activities/trip/{TRIP}?day=2027-03-14"))
    check("day=2027-03-14" in r and "page=2" in r, "the day filter is kept in the page links")
    check(redirected(demo.get(f"/activities/trip/{TRIP}?page=9")), "a page past the end goes back to the list")

    # -- FR-11: delete; CASCADE for answers, SET NULL for the reservation and the expense
    sent = db("SELECT COUNT(*) FROM notifications WHERE notif_type = 'activity_deleted'")
    r = demo.post(f"/activities/{aid}/delete", follow=True)
    check("deleted with 2 participation record(s)" in text(r), "the message counts the removed answers")
    check(db("SELECT COUNT(*) FROM activity_participants WHERE activity_id = %s", (aid,)) == 0,
          "the answers were removed (CASCADE)")
    check(db("SELECT activity_id IS NULL AND trip_id = %s FROM reservations WHERE reservation_id = %s",
             (TRIP, rid)), "the reservation stays in its trip, its activity link cleared (SET NULL)")
    check(db("SELECT activity_id IS NULL FROM expenses WHERE expense_id = %s", (eid,)),
          "the expense stays, its activity link cleared")
    check(db("SELECT COUNT(*) FROM notifications WHERE notif_type = 'activity_deleted'") == sent + 1,
          "the member who was going is notified")
    r = demo.post(f"/activities/reservations/{rid}/delete", follow=True)
    check("expense made from it was kept" in text(r)
          and db("SELECT reservation_id IS NULL FROM expenses WHERE expense_id = %s", (eid,)),
          "deleting the reservation keeps the expense made from it")

    # -- a trip where the demo user is an ordinary member
    other = db("SELECT MIN(activity_id) FROM activities WHERE trip_id = %s AND created_by <> 3", (MEMBER_TRIP,))
    check(demo.get(f"/activities/{other}").status_code == 200, "a member can see another member's activity")
    check(demo.get(f"/activities/{other}/edit").status_code == 403, "but cannot edit it")

    # -- archived trip: read-only
    archived = db("SELECT t.trip_id FROM trips t JOIN trip_members m USING (trip_id) "
                  "WHERE t.status = 'archived' AND m.user_id = 3 LIMIT 1")
    if archived:
        check(demo.get(f"/activities/trip/{archived}").status_code == 200, "an archived trip can be read")
        n = db("SELECT COUNT(*) FROM activities WHERE trip_id = %s", (archived,))
        demo.post(f"/activities/trip/{archived}/new", activity(TAG + "Too late"))
        check(db("SELECT COUNT(*) FROM activities WHERE trip_id = %s", (archived,)) == n,
              "an archived trip gets no new activity")


if __name__ == "__main__":
    run()
    print(f"\n{len(failures)} check(s) failed" if failures else "\nAll checks passed.")
    sys.exit(1 if failures else 0)
