"""Generates sql/data/02_burak_trips.sql.

Owner: Burak Ceylan
Tables: trips, trip_destinations, trip_members, trip_invitations

Run from the repository root:
    python scripts/generate_burak_data.py

The output is a plain SQL file, so teammates only need psql to load it.
Only the standard library is used and the random generator has a fixed
seed, so the same file is produced every time.

The user IDs and account creation times are read from
sql/data/01_kivanc_users_and_reference.sql, so every date stays realistic:
nobody is invited before their account exists.
    3      demo user: member of a past, an ongoing and an upcoming trip,
           plus one pending invitation, so the demo login has data
    4-70   active users used as trip creators and members
    71-72  active users with only invitations (no trip yet)
    73-76  active users with no trip and no invitation (found by Q-11)
    77-80  deactivated users: never used

Rules the generated data follows (Milestone 2, Sections 6 and 7):
    * 30 trips: past, ongoing and upcoming; 2-day to 2-week trips;
      base currency = currency of the destination country; some archived
    * 1-4 ordered stops per trip, dates inside the trip and in order
    * 3-10 members per trip; the creator is always an organizer and some
      trips have a co-organizer; a user is never in two trips at once
    * every member except the creator has an accepted invitation; extra
      declined, cancelled and pending invitations; at most one pending
      invitation per user and trip; inviter is always an organizer
    * every timestamp is before the data date (2026-12-02 12:00)
    * every stop stores the IANA time zone of its city (TIME_ZONES below)
"""

import os
import random
import re
from datetime import date, datetime, time, timedelta

OUTPUT = os.path.join("sql", "data", "02_burak_trips.sql")
USERS_FILE = os.path.join("sql", "data", "01_kivanc_users_and_reference.sql")

NOW = datetime(2026, 12, 2, 12, 0)   # the moment the sample data describes
SEED = 302

# IANA time zone of each stop: by country, with the cities of countries that
# span several zones listed separately.
TIME_ZONES = {
    "Austria": "Europe/Vienna", "Czechia": "Europe/Prague", "Denmark": "Europe/Copenhagen",
    "Finland": "Europe/Helsinki", "France": "Europe/Paris", "Germany": "Europe/Berlin",
    "Greece": "Europe/Athens", "Hungary": "Europe/Budapest", "Italy": "Europe/Rome",
    "Japan": "Asia/Tokyo", "Netherlands": "Europe/Amsterdam", "Norway": "Europe/Oslo",
    "Portugal": "Europe/Lisbon", "Slovakia": "Europe/Bratislava", "Spain": "Europe/Madrid",
    "Sweden": "Europe/Stockholm", "Switzerland": "Europe/Zurich", "Türkiye": "Europe/Istanbul",
    "United Kingdom": "Europe/London",
}
CITY_TIME_ZONES = {
    "Vancouver": "America/Vancouver", "Calgary": "America/Edmonton",
    "New York City": "America/New_York", "Philadelphia": "America/New_York",
}


def time_zone(city, country):
    return CITY_TIME_ZONES.get(city) or TIME_ZONES[country]


DEMO_USER = 3
MEMBER_POOL = range(4, 71)           # creators and members
INVITE_ONLY = (71, 72)               # invited, never members
# 73-76 are left completely unused so Q-11 has something to report.

# (name, base currency, start date, status, member target, co-organizer?,
#  description, stops [(city, country, nights)])
# The nights of the stops add up to the trip length (end - start).
TRIPS = [
    ("Cappadocia Balloon Weekend", "TRY", date(2026, 2, 13), "archived", 4, False,
     "Hot-air balloon flight at sunrise and cave hotels.",
     [("Göreme", "Türkiye", 1), ("Ürgüp", "Türkiye", 1)]),
    ("Bursa Overnight Trip", "TRY", date(2026, 3, 7), "active", 3, False,
     "Cable car, Iskender kebab and the old bazaar with one night in Bursa.",
     [("Bursa", "Türkiye", 1)]),
    ("Rome & Florence Spring Break", "EUR", date(2026, 3, 20), "archived", 5, True,
     "Classic Italy: the Colosseum, the Uffizi and the Leaning Tower.",
     [("Rome", "Italy", 2), ("Florence", "Italy", 2), ("Pisa", "Italy", 1)]),
    ("Amsterdam Tulip Days", "EUR", date(2026, 4, 17), "archived", 6, False,
     "Canals, museums and the tulip fields in April.",
     [("Amsterdam", "Netherlands", 3), ("Haarlem", "Netherlands", 1)]),
    ("London Long Weekend", "GBP", date(2026, 5, 1), "archived", 5, False,
     "Museums, a West End show and a day in Oxford.",
     [("London", "United Kingdom", 3), ("Oxford", "United Kingdom", 1)]),
    ("Aegean Coast Road Trip", "TRY", date(2026, 6, 20), "active", 8, True,
     "Driving down the Aegean coast with beach stops.",
     [("İzmir", "Türkiye", 2), ("Çeşme", "Türkiye", 2), ("Bodrum", "Türkiye", 3)]),
    ("Barcelona & Valencia Summer", "EUR", date(2026, 7, 4), "active", 7, False,
     "Gaudí, paella and the Spanish summer.",
     [("Barcelona", "Spain", 3), ("Valencia", "Spain", 2), ("Madrid", "Spain", 2)]),
    ("Swiss Alps Hiking", "CHF", date(2026, 7, 18), "active", 6, True,
     "Lake towns and mountain trails across Switzerland.",
     [("Zürich", "Switzerland", 1), ("Lucerne", "Switzerland", 2),
      ("Interlaken", "Switzerland", 3), ("Geneva", "Switzerland", 2)]),
    ("Tokyo & Kyoto Discovery", "JPY", date(2026, 8, 1), "archived", 6, False,
     "Two weeks of temples, food markets and bullet trains.",
     [("Tokyo", "Japan", 5), ("Kyoto", "Japan", 4), ("Osaka", "Japan", 3)]),
    ("Scandinavian Capitals", "SEK", date(2026, 8, 15), "active", 6, False,
     "Copenhagen, the Öresund bridge and Stockholm.",
     [("Copenhagen", "Denmark", 3), ("Malmö", "Sweden", 1), ("Stockholm", "Sweden", 3)]),
    ("Norwegian Fjords", "NOK", date(2026, 8, 24), "active", 5, False,
     "Fjord cruises and hikes on the west coast of Norway.",
     [("Oslo", "Norway", 2), ("Bergen", "Norway", 3), ("Stavanger", "Norway", 1)]),
    ("Central Europe Culture Trip", "EUR", date(2026, 9, 5), "active", 7, True,
     "Three capitals on the Danube and the Vltava by train.",
     [("Prague", "Czechia", 2), ("Vienna", "Austria", 2), ("Bratislava", "Slovakia", 2)]),
    ("Black Sea Highlands", "TRY", date(2026, 9, 12), "archived", 5, False,
     "Sumela Monastery, tea gardens and the Ayder plateau.",
     [("Trabzon", "Türkiye", 2), ("Rize", "Türkiye", 2)]),
    ("New York City Week", "USD", date(2026, 9, 26), "active", 6, False,
     "Manhattan, Brooklyn and a day trip to Philadelphia.",
     [("New York City", "United States", 4), ("Philadelphia", "United States", 2)]),
    ("Lisbon & Porto", "EUR", date(2026, 10, 9), "active", 6, False,
     "Trams, pastel de nata and port wine cellars.",
     [("Lisbon", "Portugal", 2), ("Sintra", "Portugal", 1), ("Porto", "Portugal", 3)]),
    ("Athens Weekend", "EUR", date(2026, 10, 23), "active", 4, False,
     "The Acropolis and the Plaka in two days.",
     [("Athens", "Greece", 2)]),
    ("Edinburgh Autumn Escape", "GBP", date(2026, 11, 6), "active", 5, False,
     "Castles, whisky and the Highlands in autumn.",
     [("Edinburgh", "United Kingdom", 2), ("Inverness", "United Kingdom", 1),
      ("Glasgow", "United Kingdom", 1)]),
    ("Paris Museum Marathon", "EUR", date(2026, 11, 20), "active", 6, False,
     "The Louvre, the Orsay and the Palace of Versailles.",
     [("Paris", "France", 2), ("Versailles", "France", 1)]),
    ("Berlin Christmas Markets", "EUR", date(2026, 11, 29), "active", 7, True,
     "Christmas markets in Berlin and Dresden.",
     [("Berlin", "Germany", 3), ("Dresden", "Germany", 2)]),
    ("Antalya Winter Sun", "TRY", date(2026, 11, 30), "active", 6, False,
     "Mild winter days on the Turkish Riviera.",
     [("Antalya", "Türkiye", 2), ("Alanya", "Türkiye", 2)]),
    ("Budapest City Break", "EUR", date(2026, 12, 1), "active", 5, False,
     "Thermal baths, ruin bars and a Danube cruise.",
     [("Budapest", "Hungary", 2), ("Szentendre", "Hungary", 1)]),
    ("Vienna New Year", "EUR", date(2026, 12, 28), "active", 8, True,
     "New Year's Eve in Vienna with trips to Salzburg and Munich.",
     [("Vienna", "Austria", 2), ("Salzburg", "Austria", 2), ("Munich", "Germany", 1)]),
    ("Uludağ Ski Weekend", "TRY", date(2027, 1, 15), "active", 6, False,
     "Two days of skiing on Uludağ.",
     [("Bursa", "Türkiye", 2)]),
    ("Lapland Northern Lights", "EUR", date(2027, 1, 22), "active", 5, False,
     "Husky safari, snow and the northern lights.",
     [("Rovaniemi", "Finland", 4)]),
    ("Venice Carnival", "EUR", date(2027, 2, 5), "active", 7, False,
     "Masks and parades at the Venice Carnival.",
     [("Venice", "Italy", 2), ("Padua", "Italy", 1), ("Verona", "Italy", 1)]),
    ("Canadian Winter", "CAD", date(2027, 2, 10), "active", 5, False,
     "The Rocky Mountains and the Pacific coast in winter.",
     [("Calgary", "Canada", 2), ("Vancouver", "Canada", 4)]),
    ("Istanbul Food Tour", "TRY", date(2027, 3, 12), "active", 6, False,
     "Street food, meyhanes and a Bosphorus cruise.",
     [("Istanbul", "Türkiye", 3)]),
    ("Copenhagen Design Week", "DKK", date(2027, 4, 8), "active", 4, False,
     "Design museums, bike tours and New Nordic food.",
     [("Copenhagen", "Denmark", 4)]),
    ("Andalusia Road Trip", "EUR", date(2027, 4, 23), "active", 10, True,
     "The Alhambra, flamenco and white villages by car.",
     [("Seville", "Spain", 3), ("Córdoba", "Spain", 1), ("Granada", "Spain", 2),
      ("Málaga", "Spain", 2)]),
    ("Greek Islands Hopping", "EUR", date(2027, 6, 18), "active", 9, False,
     "Ferries between Athens, Crete and Rhodes.",
     [("Athens", "Greece", 1), ("Heraklion", "Greece", 4), ("Rhodes", "Greece", 3)]),
]

# The demo user (ID 3): (trip name, role). The first one is created by the demo user.
DEMO_TRIPS = {
    "Istanbul Food Tour": "creator",
    "Paris Museum Marathon": "member",
    "Berlin Christmas Markets": "member",
}
DEMO_PENDING = "Andalusia Road Trip"

EXTRA_INVITES = {"declined": 40, "cancelled": 20, "pending": 25}


def q(value):
    """SQL literal."""
    if value is None:
        return "NULL"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, datetime):
        return "'" + value.strftime("%Y-%m-%d %H:%M:%S") + "'"
    if isinstance(value, date):
        return "'" + value.isoformat() + "'"
    return "'" + str(value).replace("'", "''") + "'"


def read_users():
    """Return {user_id: (created_at, is_active)} from Kıvanç's data file."""
    users = {}
    pattern = re.compile(r"'(user|admin)', (TRUE|FALSE), '(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)'")
    with open(USERS_FILE, encoding="utf-8") as f:
        for line in f:
            m = pattern.search(line)
            if m:
                users[len(users) + 1] = (datetime.fromisoformat(m.group(3)), m.group(2) == "TRUE")
    if len(users) < 76:
        raise SystemExit(f"Expected at least 76 users in {USERS_FILE}, found {len(users)}")
    return users


def at_hour(day, rng, lo=9, hi=21):
    return datetime.combine(day, time(rng.randint(lo, hi), rng.choice((0, 15, 30, 45))))


def between(rng, start, end):
    """A random time between two datetimes, rounded to 5 minutes."""
    if end <= start:
        return start
    seconds = rng.randint(0, int((end - start).total_seconds()))
    t = start + timedelta(seconds=seconds)
    return t.replace(second=0, microsecond=0, minute=t.minute - t.minute % 5)


def build(users):
    rng = random.Random(SEED)
    busy = {}                      # user_id -> [(start, end)] of trips they belong to
    trips, stops, members, invites = [], [], [], []

    def free(uid, start, end):
        return all(end < s or start > e for s, e in busy.get(uid, []))

    for (name, currency, start, status, target, co_org, desc, trip_stops) in TRIPS:
        end = start + timedelta(days=sum(n for _, _, n in trip_stops))

        # --- stops: consecutive, the last departure is the trip's end date
        day = start
        for order, (city, country, nights) in enumerate(trip_stops, start=1):
            stops.append((name, city, country, time_zone(city, country),
                          day, day + timedelta(days=nights), order))
            day += timedelta(days=nights)

        # latest moment an invitation can be answered: the day before the trip, before NOW
        deadline = min(datetime.combine(start - timedelta(days=1), time(22, 0)), NOW)

        def eligible(uid):
            # the account must exist a few days before the last possible answer
            return users[uid][0] < deadline - timedelta(days=3)

        # --- creator: an account that existed at least 10 days before the trip
        if DEMO_TRIPS.get(name) == "creator":
            creator = DEMO_USER
        else:
            pool = [u for u in MEMBER_POOL
                    if users[u][0] < datetime.combine(start, time(0)) - timedelta(days=10)
                    and free(u, start, end)]
            creator = rng.choice(pool)

        # --- creation time: 2-8 weeks before the trip, after the creator's account
        # was opened, and never later than a few days before NOW
        created = at_hour(start - timedelta(days=rng.randint(14, 56)), rng)
        created = max(created, users[creator][0] + timedelta(days=1))
        created = min(created, at_hour((NOW - timedelta(days=rng.randint(3, 10))).date(), rng),
                      deadline - timedelta(days=5))
        trip_members = {creator: ("organizer", created)}
        busy.setdefault(creator, []).append((start, end))

        # --- other members, each with an accepted invitation
        wanted = [DEMO_USER] if DEMO_TRIPS.get(name) == "member" else []
        pool = [u for u in MEMBER_POOL if u != creator and eligible(u) and free(u, start, end)]
        rng.shuffle(pool)
        wanted += pool[: max(0, min(target, len(pool) + 1) - 1 - len(wanted))]

        co_organizer = wanted[0] if co_org and wanted else None
        for uid in wanted:
            sent = between(rng, max(created, users[uid][0]) + timedelta(hours=1),
                           min(created + timedelta(days=10), deadline - timedelta(days=1)))
            answered = between(rng, sent + timedelta(hours=1), min(sent + timedelta(days=3), deadline))
            role = "organizer" if uid == co_organizer else "member"
            trip_members[uid] = (role, answered)
            busy.setdefault(uid, []).append((start, end))
            invites.append((name, uid, creator, "accepted", sent, answered))

        if status == "archived":
            archived_at = min(at_hour(end + timedelta(days=rng.randint(3, 20)), rng), NOW)
        else:
            archived_at = None
        trips.append((name, desc, start, end, currency, status, creator, created, archived_at,
                      trip_members))
        for uid, (role, joined) in trip_members.items():
            members.append((name, uid, role, joined))

    # --- extra invitations (declined, cancelled, pending)
    taken = {(i[0], i[1]) for i in invites} | {(m[0], m[1]) for m in members}
    for kind, count in EXTRA_INVITES.items():
        made = 0
        while made < count:
            trip = rng.choice(trips)
            name, _, start, _, _, status, creator, created, _, trip_members = trip
            upcoming = start > NOW.date()
            if kind == "pending" and not upcoming:
                continue                       # only future trips still wait for answers
            if kind == "pending" and made == 0 and DEMO_PENDING:
                uid, trip = DEMO_USER, next(t for t in trips if t[0] == DEMO_PENDING)
                name, _, start, _, _, status, creator, created, _, trip_members = trip
            else:
                uid = rng.choice(list(MEMBER_POOL) + list(INVITE_ONLY))
            if (name, uid) in taken:
                continue
            organizers = [u for u, (r, _) in trip_members.items() if r == "organizer"]
            inviter = rng.choice(organizers)
            earliest = max(trip_members[inviter][1], users[uid][0]) + timedelta(hours=1)
            deadline = min(datetime.combine(start - timedelta(days=1), time(22, 0)), NOW)
            if kind == "pending":
                earliest = max(earliest, NOW - timedelta(days=12))
            if earliest >= deadline - timedelta(hours=2):
                continue
            sent = between(rng, earliest, deadline - timedelta(hours=2))
            answered = between(rng, sent + timedelta(hours=1), min(sent + timedelta(days=3), deadline)) \
                if kind == "declined" else None
            invites.append((name, uid, inviter, kind, sent, answered))
            taken.add((name, uid))
            made += 1

    invites.sort(key=lambda i: i[4])
    return trips, stops, members, invites


def render(trips, stops, members, invites):
    out = []
    w = out.append
    w("-- Team Dynamix - BBF 302E")
    w("-- Owner: Burak Ceylan")
    w("-- Sample data for: trips, trip_destinations, trip_members, trip_invitations")
    w("-- Generated by scripts/generate_burak_data.py. Do not edit by hand.")
    w("--")
    w("-- Run AFTER sql/schema.sql and the data of users and currencies (01):")
    w("--   psql -U postgres -d team_dynamix -f sql/data/02_burak_trips.sql")
    w("--")
    w(f"-- {len(trips)} trips (past, ongoing, upcoming; "
      f"{sum(t[5] == 'archived' for t in trips)} archived), {len(stops)} stops, "
      f"{len(members)} memberships, {len(invites)} invitations.")
    w("-- User IDs: 4-70 creators and members, 3 = demo user (a past, an ongoing and an")
    w("-- upcoming trip), 71-72 only invited, 73-76 unused, 77-80 (deactivated) never used.")
    w("-- Child rows find their trip by its (unique) name, so they do not depend on trip IDs.")
    w("-- Every stop stores the IANA time zone of its city. Times are written without a")
    w("-- zone; sql/schema/02_burak_trips.sql sets the database time zone to")
    w("-- Europe/Istanbul, so every session reads them the same way.")
    w("")
    w("\\set ON_ERROR_STOP on")
    w("")
    w("-- Stop with a clear message if 01 is missing or this file was already loaded.")
    w("DO $$")
    w("BEGIN")
    w("    IF (SELECT COUNT(*) FROM users) < 76 OR NOT EXISTS (SELECT 1 FROM currencies) THEN")
    w("        RAISE EXCEPTION 'Load sql/data/01_kivanc_users_and_reference.sql first.';")
    w("    END IF;")
    w("    IF EXISTS (SELECT 1 FROM trips) THEN")
    w("        RAISE EXCEPTION 'trips is not empty: rebuild with sql/schema.sql, then load the data files in order.';")
    w("    END IF;")
    w("END $$;")
    w("")
    w("BEGIN;")
    w("")
    w("INSERT INTO trips (name, description, start_date, end_date, base_currency, status,")
    w("                   created_by, created_at, archived_at) VALUES")
    w(",\n".join(
        f"    ({q(n)}, {q(d)}, {q(s)}, {q(e)}, {q(c)}, {q(st)}, {cr}, {q(ca)}, {q(aa)})"
        for n, d, s, e, c, st, cr, ca, aa, _ in trips) + ";")
    w("")
    w("INSERT INTO trip_destinations (trip_id, city, country, timezone, arrival_date,")
    w("                               departure_date, stop_order)")
    w("SELECT t.trip_id, v.city, v.country, v.timezone, v.arrival::date, v.departure::date,")
    w("       v.stop_order")
    w("FROM (VALUES")
    w(",\n".join(f"    ({q(n)}, {q(c)}, {q(k)}, {q(z)}, {q(a)}, {q(d)}, {o})"
                 for n, c, k, z, a, d, o in stops))
    w(") AS v (trip_name, city, country, timezone, arrival, departure, stop_order)")
    w("JOIN trips t ON t.name = v.trip_name;")
    w("")
    w("INSERT INTO trip_members (trip_id, user_id, member_role, joined_at)")
    w("SELECT t.trip_id, v.user_id, v.member_role, v.joined_at::timestamptz")
    w("FROM (VALUES")
    w(",\n".join(f"    ({q(n)}, {u}, {q(r)}, {q(j)})" for n, u, r, j in members))
    w(") AS v (trip_name, user_id, member_role, joined_at)")
    w("JOIN trips t ON t.name = v.trip_name;")
    w("")
    w("INSERT INTO trip_invitations (trip_id, invited_user_id, invited_by, status, sent_at, responded_at)")
    w("SELECT t.trip_id, v.invited_user_id, v.invited_by, v.status, v.sent_at::timestamptz,")
    w("       v.responded_at::timestamptz")
    w("FROM (VALUES")
    w(",\n".join(f"    ({q(n)}, {u}, {b}, {q(s)}, {q(sa)}, {q(ra)})"
                 for n, u, b, s, sa, ra in invites))
    w(") AS v (trip_name, invited_user_id, invited_by, status, sent_at, responded_at)")
    w("JOIN trips t ON t.name = v.trip_name;")
    w("")
    w("COMMIT;")
    w("")
    w("-- Summary")
    w("SELECT 'trips' AS table_name, COUNT(*) AS row_count FROM trips")
    w("UNION ALL SELECT 'trip_destinations', COUNT(*) FROM trip_destinations")
    w("UNION ALL SELECT 'trip_members', COUNT(*) FROM trip_members")
    w("UNION ALL SELECT 'trip_invitations', COUNT(*) FROM trip_invitations;")
    return "\n".join(out) + "\n"


def main():
    users = read_users()
    trips, stops, members, invites = build(users)
    with open(OUTPUT, "w", encoding="utf-8", newline="\n") as f:
        f.write(render(trips, stops, members, invites))
    print(f"Wrote {OUTPUT}: {len(trips)} trips, {len(stops)} stops, "
          f"{len(members)} members, {len(invites)} invitations")


if __name__ == "__main__":
    main()
