"""Raw SQL of the activities module (owner: Furkan Özkan).

FR-11 create, edit and delete activities, FR-12 participation (going / maybe /
not going), FR-13 the day-by-day plan with the overlap warning (Q-05),
FR-14 reservations, FR-15 reservation lists (Q-07) and turning a reservation
into a shared expense.
Every statement is the Flask version of sql/crud/03_furkan_activities_reservations_crud.sql
or sql/queries/03_furkan_queries.sql: psql variables became psycopg2
placeholders (%(name)s), values are never put into the SQL text (NFR-03).

Permission rule (FR-11, FR-14): an activity or a reservation is changed only by
the member who created it or by an organizer of the trip, and only while the
trip is active. The rule is checked in Python for the page and again in the
WHERE clause of every UPDATE / DELETE, so a stale page cannot bypass it.
"""

# Is the logged-in user an organizer of the row's trip?
_ORGANIZER = """EXISTS (SELECT 1 FROM trip_members o
               WHERE o.trip_id = {alias}.trip_id AND o.user_id = %(user_id)s
                 AND o.member_role = 'organizer')"""

# The trip with the user's role (NULL if not a member) and the trip's local
# clock from Burak's trip_local_now(), so "upcoming" follows the trip's time zone.
TRIP = """
SELECT t.trip_id, t.name, t.start_date, t.end_date, t.status, t.base_currency,
       m.member_role AS my_role,
       trip_local_now(t.trip_id) AS now_local,
       (SELECT COUNT(*) FROM trip_members x WHERE x.trip_id = t.trip_id) AS member_count
FROM trips t
LEFT JOIN trip_members m ON m.trip_id = t.trip_id AND m.user_id = %(user_id)s
WHERE t.trip_id = %(trip_id)s
"""

# Active activity types for the form, plus the current type of an activity
# that is being edited even if the admin deactivated it (FR-05).
ACTIVITY_TYPES = """
SELECT activity_type_id, name
FROM activity_types
WHERE is_active OR activity_type_id = %(keep_id)s
ORDER BY name
"""

# Types used in this trip, for the list filter.
TRIP_TYPES = """
SELECT DISTINCT ty.activity_type_id, ty.name
FROM activities a
JOIN activity_types ty ON ty.activity_type_id = a.activity_type_id
WHERE a.trip_id = %(trip_id)s
ORDER BY ty.name
"""

CURRENCIES = """
SELECT currency_code, name
FROM currencies
ORDER BY currency_code = %(base)s DESC, currency_code
"""

# ---------------------------------------------------------------------------
# FR-11 / FR-12  Activities of a trip with their head-count and my answer
# COUNT(*) FILTER counts each status in one pass; a NULL filter is switched off.
# ---------------------------------------------------------------------------
ACTIVITY_LIST = """
SELECT a.activity_id, a.title, a.activity_date, a.start_time, a.end_time,
       a.location, a.est_cost_per_person, a.notes, a.created_by,
       u.full_name AS created_by_name, ty.name AS type_name,
       COUNT(p.user_id) FILTER (WHERE p.status = 'going')     AS going,
       COUNT(p.user_id) FILTER (WHERE p.status = 'maybe')     AS maybe,
       COUNT(p.user_id) FILTER (WHERE p.status = 'not_going') AS not_going,
       my.status AS my_status,
       (SELECT COUNT(*) FROM reservations r WHERE r.activity_id = a.activity_id) AS reservations,
       COUNT(*) OVER () AS total_rows
FROM activities a
JOIN activity_types ty ON ty.activity_type_id = a.activity_type_id
JOIN users u           ON u.user_id = a.created_by
LEFT JOIN activity_participants p  ON p.activity_id = a.activity_id
LEFT JOIN activity_participants my ON my.activity_id = a.activity_id
                                  AND my.user_id = %(user_id)s
WHERE a.trip_id = %(trip_id)s
  AND (%(type_id)s::INTEGER IS NULL OR a.activity_type_id = %(type_id)s::INTEGER)
  AND (%(day)s::DATE        IS NULL OR a.activity_date    = %(day)s::DATE)
GROUP BY a.activity_id, u.full_name, ty.name, my.status
ORDER BY a.activity_date, a.start_time NULLS FIRST, a.title, a.activity_id
LIMIT %(limit)s OFFSET %(offset)s
"""

# Q-06  Most popular activities: "going" from at least half of the members.
Q06_POPULAR = """
SELECT a.activity_id, a.title, ty.name AS type_name, a.activity_date,
       COUNT(p.user_id) FILTER (WHERE p.status = 'going') AS going,
       COUNT(p.user_id) FILTER (WHERE p.status = 'maybe') AS maybe
FROM activities a
JOIN activity_types ty ON ty.activity_type_id = a.activity_type_id
LEFT JOIN activity_participants p ON p.activity_id = a.activity_id
WHERE a.trip_id = %(trip_id)s
GROUP BY a.activity_id, a.title, ty.name, a.activity_date
HAVING COUNT(p.user_id) FILTER (WHERE p.status = 'going')
       >= (SELECT COUNT(*) / 2.0 FROM trip_members m WHERE m.trip_id = a.trip_id)
ORDER BY going DESC, a.activity_date, a.title
LIMIT 5
"""

# One activity with its trip; only members of the trip may see it.
ACTIVITY_ONE = f"""
SELECT a.*, ty.name AS type_name, u.full_name AS created_by_name,
       t.name AS trip_name, t.status AS trip_status, t.start_date, t.end_date,
       t.base_currency,
       (a.created_by = %(user_id)s OR {_ORGANIZER.format(alias='a')}) AS can_change
FROM activities a
JOIN activity_types ty ON ty.activity_type_id = a.activity_type_id
JOIN users u           ON u.user_id = a.created_by
JOIN trips t           ON t.trip_id = a.trip_id
WHERE a.activity_id = %(activity_id)s
  AND EXISTS (SELECT 1 FROM trip_members m
              WHERE m.trip_id = a.trip_id AND m.user_id = %(user_id)s)
"""

# Every member of the trip with their answer (NULL = not answered yet).
PARTICIPANTS = """
SELECT u.user_id, u.full_name, u.is_active, p.status, p.updated_at
FROM activities a
JOIN trip_members m ON m.trip_id = a.trip_id
JOIN users u        ON u.user_id = m.user_id
LEFT JOIN activity_participants p ON p.activity_id = a.activity_id
                                 AND p.user_id = u.user_id
WHERE a.activity_id = %(activity_id)s
ORDER BY CASE p.status WHEN 'going' THEN 1 WHEN 'maybe' THEN 2
                       WHEN 'not_going' THEN 3 ELSE 4 END, u.full_name
"""

# Reservations and expenses linked to one activity.
LINKED_RESERVATIONS = """
SELECT r.reservation_id, r.reservation_type, r.provider, r.start_datetime,
       r.cost, r.currency_code, r.status
FROM reservations r
WHERE r.activity_id = %(activity_id)s
ORDER BY r.start_datetime
"""

LINKED_EXPENSES = """
SELECT e.expense_id, e.description, e.amount, e.currency_code
FROM expenses e
WHERE e.activity_id = %(activity_id)s
ORDER BY e.expense_date, e.expense_id
"""

# ---------------------------------------------------------------------------
# FR-11  Create, edit, delete
# INSERT ... SELECT inserts nothing (RETURNING gives no row) when the trip is
# archived, the user is not a member, the type is inactive or the date lies
# outside the trip: the page then shows an error instead of saving bad data.
# ---------------------------------------------------------------------------
ACTIVITY_INSERT = """
INSERT INTO activities (trip_id, activity_type_id, created_by, title, activity_date,
                        start_time, end_time, location, est_cost_per_person, notes)
SELECT t.trip_id, ty.activity_type_id, %(user_id)s, %(title)s, %(activity_date)s,
       %(start_time)s, %(end_time)s, %(location)s, %(est_cost)s, %(notes)s
FROM trips t
JOIN activity_types ty ON ty.activity_type_id = %(type_id)s AND ty.is_active
WHERE t.trip_id = %(trip_id)s AND t.status = 'active'
  AND %(activity_date)s::DATE BETWEEN t.start_date AND t.end_date
  AND EXISTS (SELECT 1 FROM trip_members m
              WHERE m.trip_id = t.trip_id AND m.user_id = %(user_id)s)
RETURNING activity_id, title
"""

# The creator joins their own activity (FR-12), in the same transaction.
CREATOR_GOING = """
INSERT INTO activity_participants (activity_id, user_id, status)
VALUES (%(activity_id)s, %(user_id)s, 'going')
ON CONFLICT (activity_id, user_id) DO NOTHING
"""

ACTIVITY_UPDATE = f"""
UPDATE activities a
SET activity_type_id = %(type_id)s, title = %(title)s, activity_date = %(activity_date)s,
    start_time = %(start_time)s, end_time = %(end_time)s, location = %(location)s,
    est_cost_per_person = %(est_cost)s, notes = %(notes)s
FROM trips t
WHERE a.activity_id = %(activity_id)s
  AND t.trip_id = a.trip_id AND t.status = 'active'
  AND %(activity_date)s::DATE BETWEEN t.start_date AND t.end_date
  AND (a.created_by = %(user_id)s OR {_ORGANIZER.format(alias='a')})
RETURNING a.activity_id, a.title
"""

# Delete (FR-11): lock the row and count who answered, then notify the members
# who said going / maybe, then DELETE. activity_participants rows go with
# ON DELETE CASCADE; reservations and expenses stay, their link is cleared by
# ON DELETE SET NULL. All in one transaction (see routes.delete).
ACTIVITY_LOCK = f"""
SELECT a.activity_id, a.title, a.trip_id,
       (SELECT COUNT(*) FROM activity_participants p
        WHERE p.activity_id = a.activity_id) AS answers,
       (SELECT COUNT(*) FROM reservations r WHERE r.activity_id = a.activity_id) AS reservations,
       (SELECT COUNT(*) FROM expenses e WHERE e.activity_id = a.activity_id)     AS expenses
FROM activities a
JOIN trips t ON t.trip_id = a.trip_id
WHERE a.activity_id = %(activity_id)s AND t.status = 'active'
  AND (a.created_by = %(user_id)s OR {_ORGANIZER.format(alias='a')})
FOR UPDATE OF a
"""

NOTIFY_ACTIVITY_DELETED = """
INSERT INTO notifications (user_id, trip_id, notif_type, message)
SELECT p.user_id, a.trip_id, 'activity_deleted',
       LEFT(me.full_name || ' removed "' || a.title || '" (' ||
            to_char(a.activity_date, 'DD Mon') || ') from "' || t.name || '"', 255)
FROM activities a
JOIN trips t ON t.trip_id = a.trip_id
JOIN activity_participants p ON p.activity_id = a.activity_id
JOIN users me ON me.user_id = %(user_id)s
WHERE a.activity_id = %(activity_id)s
  AND p.status IN ('going', 'maybe') AND p.user_id <> %(user_id)s
"""

ACTIVITY_DELETE = """
DELETE FROM activities WHERE activity_id = %(activity_id)s
"""

# ---------------------------------------------------------------------------
# FR-12  Participation: one upsert sets or changes the answer
# ---------------------------------------------------------------------------
PARTICIPATION_UPSERT = """
INSERT INTO activity_participants (activity_id, user_id, status)
SELECT a.activity_id, %(user_id)s, %(status)s
FROM activities a
JOIN trips t ON t.trip_id = a.trip_id AND t.status = 'active'
WHERE a.activity_id = %(activity_id)s
  AND EXISTS (SELECT 1 FROM trip_members m
              WHERE m.trip_id = a.trip_id AND m.user_id = %(user_id)s)
ON CONFLICT (activity_id, user_id)
DO UPDATE SET status = EXCLUDED.status, updated_at = CURRENT_TIMESTAMP
RETURNING status
"""

PARTICIPATION_DELETE = """
DELETE FROM activity_participants p
USING activities a, trips t
WHERE p.activity_id = %(activity_id)s AND p.user_id = %(user_id)s
  AND a.activity_id = p.activity_id AND t.trip_id = a.trip_id AND t.status = 'active'
RETURNING p.status
"""

# ---------------------------------------------------------------------------
# FR-13  Day-by-day plan: activities and reservations in one timeline.
# UNION ALL of two differently shaped tables; my answer is shown next to
# every activity. Cancelled reservations are left out.
# ---------------------------------------------------------------------------
ITINERARY = """
SELECT item_date, start_time, end_time, kind, item_id, title, subtitle, place, status
FROM (
    SELECT a.activity_date AS item_date, a.start_time, a.end_time,
           'activity' AS kind, a.activity_id AS item_id, a.title,
           ty.name AS subtitle, a.location AS place,
           COALESCE(p.status, 'no answer') AS status
    FROM activities a
    JOIN activity_types ty ON ty.activity_type_id = a.activity_type_id
    LEFT JOIN activity_participants p ON p.activity_id = a.activity_id
                                     AND p.user_id = %(user_id)s
    WHERE a.trip_id = %(trip_id)s
    UNION ALL
    SELECT r.start_datetime::DATE, r.start_datetime::TIME,
           CASE WHEN r.end_datetime::DATE = r.start_datetime::DATE
                THEN r.end_datetime::TIME END,
           'reservation', r.reservation_id, r.provider,
           INITCAP(r.reservation_type), r.address, r.status
    FROM reservations r
    WHERE r.trip_id = %(trip_id)s AND r.status <> 'cancelled'
) timeline
ORDER BY item_date, start_time NULLS FIRST, kind, title
"""

# Q-05  Overlapping activities of the logged-in member: self-join on the same
# trip and day where the time ranges intersect, and the member did not say
# "not going" to either of them. a1.activity_id < a2.activity_id gives each
# pair once.
Q05_OVERLAPS = """
SELECT a1.activity_date,
       a1.activity_id AS id_1, a1.title AS title_1, a1.start_time AS start_1, a1.end_time AS end_1,
       a2.activity_id AS id_2, a2.title AS title_2, a2.start_time AS start_2, a2.end_time AS end_2
FROM activities a1
JOIN activities a2
  ON  a2.trip_id = a1.trip_id
  AND a2.activity_date = a1.activity_date
  AND a1.activity_id < a2.activity_id
  AND a1.start_time < a2.end_time
  AND a2.start_time < a1.end_time
JOIN activity_participants p1
  ON p1.activity_id = a1.activity_id AND p1.user_id = %(user_id)s AND p1.status <> 'not_going'
JOIN activity_participants p2
  ON p2.activity_id = a2.activity_id AND p2.user_id = %(user_id)s AND p2.status <> 'not_going'
WHERE a1.trip_id = %(trip_id)s
ORDER BY a1.activity_date, a1.start_time
"""

# ---------------------------------------------------------------------------
# FR-14 / FR-15  Reservations of a trip, filtered by type and status, with
# the activity they belong to and the expense they were turned into.
# ---------------------------------------------------------------------------
# The filters are shared by the list and its totals. "Upcoming" and "past"
# are measured on the trip's local clock, like Q-07.
_RESERVATION_FILTERS = """
WHERE r.trip_id = %(trip_id)s
  AND (%(rtype)s::TEXT  IS NULL OR r.reservation_type = %(rtype)s::TEXT)
  AND (%(status)s::TEXT IS NULL OR r.status = %(status)s::TEXT)
  AND (%(when)s::TEXT   IS NULL
       OR (%(when)s::TEXT = 'upcoming' AND r.start_datetime >= trip_local_now(r.trip_id))
       OR (%(when)s::TEXT = 'past'     AND r.start_datetime <  trip_local_now(r.trip_id)))
"""

RESERVATION_LIST = f"""
SELECT r.reservation_id, r.reservation_type, r.provider, r.confirmation_code,
       r.start_datetime, r.end_datetime, r.address, r.cost, r.currency_code,
       r.status, r.created_by, u.full_name AS created_by_name,
       r.activity_id, a.title AS activity_title,
       e.expense_id,
       COUNT(*) OVER () AS total_rows
FROM reservations r
JOIN users u            ON u.user_id = r.created_by
LEFT JOIN activities a  ON a.activity_id = r.activity_id
LEFT JOIN expenses e    ON e.reservation_id = r.reservation_id
{_RESERVATION_FILTERS}
ORDER BY r.start_datetime, r.reservation_id
LIMIT %(limit)s OFFSET %(offset)s
"""

# Cost of the filtered reservations per currency, cancelled ones left out.
RESERVATION_TOTALS = f"""
SELECT r.currency_code, SUM(r.cost) AS total
FROM reservations r
{_RESERVATION_FILTERS}
  AND r.status <> 'cancelled'
GROUP BY r.currency_code
ORDER BY r.currency_code
"""

# Q-07  Upcoming, non-cancelled reservations not yet turned into an expense:
# anti-join (LEFT JOIN expenses ... IS NULL). "Upcoming" is measured on the
# trip's local clock, because start_datetime is a local time without a zone.
Q07_UNCONVERTED = """
SELECT r.reservation_id, r.reservation_type, r.provider, r.start_datetime,
       r.cost, r.currency_code, r.status, u.full_name AS created_by_name
FROM reservations r
JOIN users u         ON u.user_id = r.created_by
LEFT JOIN expenses e ON e.reservation_id = r.reservation_id
WHERE r.trip_id = %(trip_id)s
  AND r.status <> 'cancelled'
  AND e.expense_id IS NULL
  AND r.start_datetime >= trip_local_now(r.trip_id)
ORDER BY r.start_datetime
"""

RESERVATION_ONE = f"""
SELECT r.*, u.full_name AS created_by_name, a.title AS activity_title,
       t.name AS trip_name, t.status AS trip_status, t.start_date, t.end_date,
       t.base_currency, e.expense_id,
       (r.created_by = %(user_id)s OR {_ORGANIZER.format(alias='r')}) AS can_change
FROM reservations r
JOIN users u           ON u.user_id = r.created_by
JOIN trips t           ON t.trip_id = r.trip_id
LEFT JOIN activities a ON a.activity_id = r.activity_id
LEFT JOIN expenses e   ON e.reservation_id = r.reservation_id
WHERE r.reservation_id = %(reservation_id)s
  AND EXISTS (SELECT 1 FROM trip_members m
              WHERE m.trip_id = r.trip_id AND m.user_id = %(user_id)s)
"""

# Activities of the trip a reservation can be linked to.
TRIP_ACTIVITIES = """
SELECT activity_id, title, activity_date, start_time
FROM activities
WHERE trip_id = %(trip_id)s
ORDER BY activity_date, start_time NULLS FIRST, title
"""

RESERVATION_INSERT = """
INSERT INTO reservations (trip_id, activity_id, created_by, reservation_type, provider,
                          confirmation_code, start_datetime, end_datetime, address,
                          cost, currency_code, status)
SELECT t.trip_id, %(activity_id)s, %(user_id)s, %(rtype)s, %(provider)s,
       %(confirmation_code)s, %(start_datetime)s, %(end_datetime)s, %(address)s,
       %(cost)s, cur.currency_code, %(status)s
FROM trips t
JOIN currencies cur ON cur.currency_code = %(currency_code)s
WHERE t.trip_id = %(trip_id)s AND t.status = 'active'
  AND EXISTS (SELECT 1 FROM trip_members m
              WHERE m.trip_id = t.trip_id AND m.user_id = %(user_id)s)
  AND (%(activity_id)s::INTEGER IS NULL
       OR EXISTS (SELECT 1 FROM activities a
                  WHERE a.activity_id = %(activity_id)s AND a.trip_id = t.trip_id))
RETURNING reservation_id, provider
"""

RESERVATION_UPDATE = f"""
UPDATE reservations r
SET activity_id = %(activity_id)s, reservation_type = %(rtype)s, provider = %(provider)s,
    confirmation_code = %(confirmation_code)s, start_datetime = %(start_datetime)s,
    end_datetime = %(end_datetime)s, address = %(address)s, cost = %(cost)s,
    currency_code = %(currency_code)s, status = %(status)s, updated_at = CURRENT_TIMESTAMP
FROM trips t
WHERE r.reservation_id = %(reservation_id)s
  AND t.trip_id = r.trip_id AND t.status = 'active'
  AND (r.created_by = %(user_id)s OR {_ORGANIZER.format(alias='r')})
  AND (%(activity_id)s::INTEGER IS NULL
       OR EXISTS (SELECT 1 FROM activities a
                  WHERE a.activity_id = %(activity_id)s AND a.trip_id = r.trip_id))
RETURNING r.reservation_id, r.provider, r.status
"""

# A status change is announced to the other members of the trip (FR-25 type
# 'reservation_status'), in the same transaction as the UPDATE.
NOTIFY_RESERVATION_STATUS = """
INSERT INTO notifications (user_id, trip_id, notif_type, message)
SELECT m.user_id, r.trip_id, 'reservation_status',
       LEFT(me.full_name || ' marked the ' || r.reservation_type || ' "' || r.provider ||
            '" as ' || r.status || ' in "' || t.name || '"', 255)
FROM reservations r
JOIN trips t        ON t.trip_id = r.trip_id
JOIN trip_members m ON m.trip_id = r.trip_id
JOIN users me       ON me.user_id = %(user_id)s
WHERE r.reservation_id = %(reservation_id)s AND m.user_id <> %(user_id)s
"""

# Delete (FR-14). An expense made from the reservation stays; its link is
# cleared by ON DELETE SET NULL on expenses.reservation_id.
RESERVATION_DELETE = f"""
DELETE FROM reservations r
USING trips t
WHERE r.reservation_id = %(reservation_id)s
  AND t.trip_id = r.trip_id AND t.status = 'active'
  AND (r.created_by = %(user_id)s OR {_ORGANIZER.format(alias='r')})
RETURNING r.provider
"""

# ---------------------------------------------------------------------------
# FR-15  Turn a reservation into a shared expense.
# The expense keeps reservation_id, which is UNIQUE in Rabia's expenses table,
# so a second conversion is refused by the database (23505). The shares, the
# sum check (NFR-04) and the notifications reuse the SQL of the expenses module.
# The exchange rate to the trip currency is stored at conversion time (NFR-10).
# ---------------------------------------------------------------------------
EXPENSE_CATEGORIES = """
SELECT category_id, name
FROM expense_categories
WHERE is_active
ORDER BY name
"""

EXPENSE_FROM_RESERVATION = f"""
INSERT INTO expenses (trip_id, category_id, paid_by, created_by, activity_id,
                      reservation_id, description, amount, currency_code,
                      exchange_rate, expense_date, split_method)
SELECT r.trip_id, cat.category_id, %(paid_by)s, %(user_id)s, r.activity_id,
       r.reservation_id,
       LEFT(INITCAP(r.reservation_type) || ': ' || r.provider, 200),
       r.cost, r.currency_code,
       ROUND(cur.rate_to_try / base.rate_to_try, 6),
       LEAST(GREATEST(r.start_datetime::DATE, t.start_date), t.end_date),
       'equal'
FROM reservations r
JOIN trips t                ON t.trip_id = r.trip_id
JOIN currencies base        ON base.currency_code = t.base_currency
JOIN currencies cur         ON cur.currency_code  = r.currency_code
JOIN expense_categories cat ON cat.category_id    = %(category_id)s AND cat.is_active
WHERE r.reservation_id = %(reservation_id)s
  AND r.status <> 'cancelled' AND r.cost > 0 AND t.status = 'active'
  AND (r.created_by = %(user_id)s OR {_ORGANIZER.format(alias='r')})
  AND EXISTS (SELECT 1 FROM trip_members m JOIN users u ON u.user_id = m.user_id
              WHERE m.trip_id = r.trip_id AND m.user_id = %(paid_by)s AND u.is_active)
RETURNING expense_id, amount, currency_code, ROUND(amount * exchange_rate, 2) AS amount_in_base
"""

# Active members of the trip for the payer and participant lists.
ACTIVE_MEMBERS = """
SELECT u.user_id, u.full_name
FROM trip_members m
JOIN users u ON u.user_id = m.user_id
WHERE m.trip_id = %(trip_id)s AND u.is_active
ORDER BY u.full_name
"""
