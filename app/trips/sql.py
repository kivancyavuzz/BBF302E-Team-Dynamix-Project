"""Raw SQL of the trips module (owner: Burak Ceylan, FR-06 - FR-10, Q-08, Q-09).

Every statement is the Flask version of sql/crud/02_burak_trips_crud.sql or
sql/queries/02_burak_queries.sql: psql variables became psycopg2 placeholders
(%(name)s), values are never put into the SQL text (NFR-03).
"""

# Local clock of a trip (time-zone feedback): today / now / zone at its stops.
_LOCAL = """
CROSS JOIN LATERAL (SELECT trip_local_now(t.trip_id)              AS now_local,
                           trip_local_now(t.trip_id)::date        AS today,
                           trip_timezone(t.trip_id, CURRENT_DATE) AS tz) lt
"""

_PHASE = """
CASE WHEN t.status = 'archived'  THEN 'archived'
     WHEN t.start_date > lt.today THEN 'upcoming'
     WHEN t.end_date   < lt.today THEN 'past'
     ELSE 'ongoing' END
"""

# Balance of a member in a trip, in the trip's base currency:
# paid expenses - own shares + confirmed payments sent - confirmed payments received.
BALANCE = """
  COALESCE((SELECT SUM(e.amount * e.exchange_rate) FROM expenses e
            WHERE e.trip_id = {m}.trip_id AND e.paid_by = {m}.user_id), 0)
- COALESCE((SELECT SUM(s.share_amount * e.exchange_rate) FROM expense_shares s
            JOIN expenses e ON e.expense_id = s.expense_id
            WHERE e.trip_id = {m}.trip_id AND s.user_id = {m}.user_id), 0)
+ COALESCE((SELECT SUM(p.amount * p.exchange_rate) FROM payments p
            WHERE p.trip_id = {m}.trip_id AND p.payer_id = {m}.user_id
              AND p.status = 'confirmed'), 0)
- COALESCE((SELECT SUM(p.amount * p.exchange_rate) FROM payments p
            WHERE p.trip_id = {m}.trip_id AND p.receiver_id = {m}.user_id
              AND p.status = 'confirmed'), 0)
"""

# ---------------------------------------------------------------------------
# Q-08  Trip list / dashboard of a user (FR-07), with the filters of FR-07:
# destination city, phase and a date range. The phase is computed with CASE
# from the trip's local date; correlated subqueries give the member count,
# the route, the money spent and the next activity.
# ---------------------------------------------------------------------------
TRIP_LIST = f"""
SELECT *
FROM (
    SELECT t.trip_id, t.name, t.start_date, t.end_date, t.status, t.base_currency,
           m.member_role AS my_role,
           {_PHASE} AS phase,
           (SELECT COUNT(*) FROM trip_members m2 WHERE m2.trip_id = t.trip_id) AS members,
           (SELECT string_agg(d.city, ' → ' ORDER BY d.stop_order)
            FROM trip_destinations d WHERE d.trip_id = t.trip_id)            AS route,
           lt.tz AS time_zone,
           COALESCE((SELECT ROUND(SUM(e.amount * e.exchange_rate), 2)
                     FROM expenses e WHERE e.trip_id = t.trip_id), 0)        AS total_spent,
           (SELECT a.title || ' · ' || to_char(a.activity_date, 'DD Mon')
                   || COALESCE(' ' || to_char(a.start_time, 'HH24:MI'), '')
            FROM activities a
            WHERE a.trip_id = t.trip_id
              AND (a.activity_date > lt.today
                   OR (a.activity_date = lt.today
                       AND COALESCE(a.start_time, '23:59') >= lt.now_local::time))
            ORDER BY a.activity_date, a.start_time NULLS LAST
            LIMIT 1)                                                         AS next_activity,
           ABS(t.start_date - lt.today)                                      AS distance
    FROM trips t
    JOIN trip_members m ON m.trip_id = t.trip_id AND m.user_id = %(user_id)s
    {_LOCAL}
    WHERE (%(city)s = ''
           OR EXISTS (SELECT 1 FROM trip_destinations d
                      WHERE d.trip_id = t.trip_id AND d.city ILIKE %(city_pattern)s))
      AND (%(date_from)s::date IS NULL OR t.end_date   >= %(date_from)s::date)
      AND (%(date_to)s::date   IS NULL OR t.start_date <= %(date_to)s::date)
) q
WHERE %(phase)s = '' OR q.phase = %(phase)s
ORDER BY q.phase = 'archived', q.distance, q.trip_id
"""

# One trip with the role of the logged-in user (NULL if not a member).
TRIP_ONE = f"""
SELECT t.trip_id, t.name, t.description, t.start_date, t.end_date, t.status,
       t.base_currency, c.symbol AS currency_symbol, t.created_at, t.archived_at,
       u.full_name AS created_by_name,
       me.member_role AS my_role,
       {_PHASE} AS phase,
       lt.tz AS time_zone, lt.now_local,
       (SELECT COUNT(*) FROM activities a WHERE a.trip_id = t.trip_id)  AS activities,
       (SELECT COUNT(*) FROM expenses e WHERE e.trip_id = t.trip_id)    AS expenses,
       COALESCE((SELECT ROUND(SUM(e.amount * e.exchange_rate), 2)
                 FROM expenses e WHERE e.trip_id = t.trip_id), 0)       AS total_spent,
       EXISTS (SELECT 1 FROM expenses e WHERE e.trip_id = t.trip_id)
       OR EXISTS (SELECT 1 FROM payments p WHERE p.trip_id = t.trip_id) AS has_money
FROM trips t
JOIN users u      ON u.user_id = t.created_by
JOIN currencies c ON c.currency_code = t.base_currency
LEFT JOIN trip_members me ON me.trip_id = t.trip_id AND me.user_id = %(user_id)s
{_LOCAL}
WHERE t.trip_id = %(trip_id)s
"""

STOPS = """
SELECT d.destination_id, d.stop_order, d.city, d.country, d.timezone,
       d.arrival_date, d.departure_date,
       d.departure_date - d.arrival_date                         AS nights,
       to_char(now() AT TIME ZONE d.timezone, 'HH24:MI')          AS local_time,
       ROUND(EXTRACT(EPOCH FROM (now() AT TIME ZONE d.timezone)
                                - (now() AT TIME ZONE 'Europe/Istanbul')) / 3600, 1)
                                                                  AS hours_from_istanbul
FROM trip_destinations d
WHERE d.trip_id = %(trip_id)s
ORDER BY d.stop_order
"""

MEMBERS = f"""
SELECT u.user_id, u.full_name, u.email, m.member_role, m.joined_at,
       ROUND({BALANCE.format(m='m')}, 2) AS balance
FROM trip_members m
JOIN users u ON u.user_id = m.user_id
WHERE m.trip_id = %(trip_id)s
ORDER BY m.member_role = 'organizer' DESC, m.joined_at, u.full_name
"""

INVITATIONS_OF_TRIP = """
SELECT i.invitation_id, i.status, i.sent_at, i.responded_at,
       invitee.full_name AS invitee, invitee.email AS invitee_email,
       inviter.full_name AS inviter
FROM trip_invitations i
JOIN users invitee ON invitee.user_id = i.invited_user_id
JOIN users inviter ON inviter.user_id = i.invited_by
WHERE i.trip_id = %(trip_id)s
ORDER BY i.status = 'pending' DESC, i.sent_at DESC
"""

# ---------------------------------------------------------------------------
# Q-09  Sole organizers (FR-03, FR-10): is the user the only organizer of the
# active trips? Run before leaving, stepping down and (Kıvanç) deactivation.
# ---------------------------------------------------------------------------
SOLE_ORGANIZER_TRIPS = """
SELECT t.trip_id, t.name
FROM trip_members m
JOIN trips t ON t.trip_id = m.trip_id
WHERE m.user_id = %(user_id)s
  AND m.member_role = 'organizer'
  AND t.status = 'active'
  AND NOT EXISTS (SELECT 1 FROM trip_members o
                  WHERE o.trip_id = m.trip_id
                    AND o.user_id <> m.user_id
                    AND o.member_role = 'organizer')
ORDER BY t.start_date
"""

MY_INVITATIONS = f"""
SELECT i.invitation_id, i.status, i.sent_at, i.responded_at,
       t.trip_id, t.name AS trip_name, t.start_date, t.end_date, t.status AS trip_status,
       inviter.full_name AS inviter,
       (SELECT string_agg(d.city, ' → ' ORDER BY d.stop_order)
        FROM trip_destinations d WHERE d.trip_id = t.trip_id)            AS route,
       (SELECT COUNT(*) FROM trip_members m WHERE m.trip_id = t.trip_id) AS members,
       EXISTS (SELECT 1 FROM trip_members m
               WHERE m.trip_id = t.trip_id AND m.user_id = i.invited_user_id) AS is_member
FROM trip_invitations i
JOIN trips t       ON t.trip_id = i.trip_id
JOIN users inviter ON inviter.user_id = i.invited_by
WHERE i.invited_user_id = %(user_id)s
ORDER BY i.status = 'pending' DESC, i.sent_at DESC
LIMIT 50
"""

PENDING_COUNT = """
SELECT COUNT(*) AS n FROM trip_invitations
WHERE invited_user_id = %(user_id)s AND status = 'pending'
"""

# ---------------------------------------------------------------------------
# Writes (FR-06 - FR-10). Each rule that needs the user's role or other rows is
# part of the WHERE clause, so an unauthorised or invalid change affects 0 rows.
# ---------------------------------------------------------------------------
TRIP_INSERT = """
INSERT INTO trips (name, description, start_date, end_date, base_currency, created_by)
VALUES (%(name)s, %(description)s, %(start_date)s, %(end_date)s, %(base_currency)s, %(user_id)s)
RETURNING trip_id
"""

ORGANIZER_INSERT = """
INSERT INTO trip_members (trip_id, user_id, member_role)
VALUES (%(trip_id)s, %(user_id)s, 'organizer')
"""

# What would fall outside new trip dates: stops (FR-08) and the activities,
# reservations and expenses of the other modules, which all must lie inside
# the trip (FR-11, FR-14, FR-16). The edit is refused while any count is > 0.
OUTSIDE_NEW_DATES = """
SELECT
  (SELECT COUNT(*) FROM trip_destinations d WHERE d.trip_id = %(trip_id)s
     AND (d.arrival_date < %(start_date)s OR d.departure_date > %(end_date)s)) AS stops,
  (SELECT COUNT(*) FROM activities a WHERE a.trip_id = %(trip_id)s
     AND a.activity_date NOT BETWEEN %(start_date)s AND %(end_date)s)          AS activities,
  (SELECT COUNT(*) FROM reservations r WHERE r.trip_id = %(trip_id)s
     AND r.start_datetime::date NOT BETWEEN %(start_date)s AND %(end_date)s)   AS reservations,
  (SELECT COUNT(*) FROM expenses e WHERE e.trip_id = %(trip_id)s
     AND e.expense_date NOT BETWEEN %(start_date)s AND %(end_date)s)           AS expenses
"""

# Only an organizer of an active trip may edit it; nothing of the trip may fall
# outside the new dates, and the base currency stays fixed once money is
# recorded (every exchange_rate is a rate to it, NFR-10).
TRIP_UPDATE = """
UPDATE trips t
SET name = %(name)s, description = %(description)s, start_date = %(start_date)s,
    end_date = %(end_date)s, base_currency = %(base_currency)s
WHERE t.trip_id = %(trip_id)s
  AND t.status = 'active'
  AND EXISTS (SELECT 1 FROM trip_members m
              WHERE m.trip_id = t.trip_id AND m.user_id = %(user_id)s
                AND m.member_role = 'organizer')
  AND NOT EXISTS (SELECT 1 FROM trip_destinations d
                  WHERE d.trip_id = t.trip_id
                    AND (d.arrival_date < %(start_date)s OR d.departure_date > %(end_date)s))
  AND NOT EXISTS (SELECT 1 FROM activities a
                  WHERE a.trip_id = t.trip_id
                    AND a.activity_date NOT BETWEEN %(start_date)s AND %(end_date)s)
  AND NOT EXISTS (SELECT 1 FROM reservations r
                  WHERE r.trip_id = t.trip_id
                    AND r.start_datetime::date NOT BETWEEN %(start_date)s AND %(end_date)s)
  AND NOT EXISTS (SELECT 1 FROM expenses e
                  WHERE e.trip_id = t.trip_id
                    AND e.expense_date NOT BETWEEN %(start_date)s AND %(end_date)s)
  AND (t.base_currency = %(base_currency)s
       OR (NOT EXISTS (SELECT 1 FROM expenses e WHERE e.trip_id = t.trip_id)
           AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.trip_id = t.trip_id)))
RETURNING trip_id
"""

TRIP_ARCHIVE = """
UPDATE trips t
SET status = 'archived', archived_at = CURRENT_TIMESTAMP
WHERE t.trip_id = %(trip_id)s AND t.status = 'active'
  AND EXISTS (SELECT 1 FROM trip_members m
              WHERE m.trip_id = t.trip_id AND m.user_id = %(user_id)s
                AND m.member_role = 'organizer')
RETURNING trip_id
"""

# An archived trip is read-only: its open invitations are cancelled with it.
INVITATIONS_CANCEL_OPEN = """
UPDATE trip_invitations
SET status = 'cancelled', responded_at = CURRENT_TIMESTAMP
WHERE trip_id = %(trip_id)s AND status = 'pending'
"""

# ON DELETE RESTRICT on expenses / payments refuses a trip with money records;
# the NOT EXISTS checks state the same rule so the result is 0 rows, not an error.
TRIP_DELETE = """
DELETE FROM trips t
WHERE t.trip_id = %(trip_id)s
  AND EXISTS (SELECT 1 FROM trip_members m
              WHERE m.trip_id = t.trip_id AND m.user_id = %(user_id)s
                AND m.member_role = 'organizer')
  AND NOT EXISTS (SELECT 1 FROM expenses e WHERE e.trip_id = t.trip_id)
  AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.trip_id = t.trip_id)
RETURNING name
"""

# Concurrency (TA feedback): every change of membership or roles first locks the
# trip row, so two organizers leaving at the same moment are serialised and
# the second one sees that the first has already gone.
LOCK_TRIP = "SELECT trip_id, status FROM trips WHERE trip_id = %(trip_id)s FOR UPDATE"

# New stop at the end of the route; dates must lie inside the trip (a rule over
# two tables, so it is part of the INSERT ... SELECT, not a CHECK).
STOP_INSERT = """
INSERT INTO trip_destinations (trip_id, city, country, timezone, arrival_date,
                               departure_date, stop_order)
SELECT t.trip_id, %(city)s, %(country)s, %(timezone)s, %(arrival_date)s, %(departure_date)s,
       COALESCE((SELECT MAX(d.stop_order) FROM trip_destinations d
                 WHERE d.trip_id = t.trip_id), 0) + 1
FROM trips t
WHERE t.trip_id = %(trip_id)s AND t.status = 'active'
  AND %(arrival_date)s >= t.start_date AND %(departure_date)s <= t.end_date
RETURNING destination_id, stop_order
"""

STOP_UPDATE = """
UPDATE trip_destinations d
SET city = %(city)s, country = %(country)s, timezone = %(timezone)s,
    arrival_date = %(arrival_date)s, departure_date = %(departure_date)s
FROM trips t
WHERE d.destination_id = %(destination_id)s AND d.trip_id = %(trip_id)s
  AND t.trip_id = d.trip_id AND t.status = 'active'
  AND %(arrival_date)s >= t.start_date AND %(departure_date)s <= t.end_date
RETURNING d.destination_id
"""

STOP_ONE = """
SELECT destination_id, stop_order, city, country, timezone, arrival_date, departure_date
FROM trip_destinations
WHERE destination_id = %(destination_id)s AND trip_id = %(trip_id)s
"""

# UNIQUE (trip_id, stop_order) is checked after every row, so stops are first
# moved out of the way (+1000) and then given their final numbers.
STOP_DELETE = """
DELETE FROM trip_destinations
WHERE destination_id = %(destination_id)s AND trip_id = %(trip_id)s
RETURNING stop_order, city
"""
STOPS_PARK_AFTER = """
UPDATE trip_destinations SET stop_order = stop_order + 1000
WHERE trip_id = %(trip_id)s AND stop_order > %(stop_order)s
"""
STOPS_CLOSE_GAP = """
UPDATE trip_destinations SET stop_order = stop_order - 1001
WHERE trip_id = %(trip_id)s AND stop_order > 1000
"""
STOP_NEIGHBOUR = """
SELECT destination_id, stop_order FROM trip_destinations
WHERE trip_id = %(trip_id)s AND stop_order = %(stop_order)s
"""
STOPS_PARK_TWO = """
UPDATE trip_destinations SET stop_order = stop_order + 1000
WHERE trip_id = %(trip_id)s AND destination_id IN (%(a)s, %(b)s)
"""
STOP_SET_ORDER = """
UPDATE trip_destinations SET stop_order = %(stop_order)s
WHERE destination_id = %(destination_id)s
"""

# Only an organizer invites, only an active user who is not a member yet.
# The partial UNIQUE index uq_one_pending_invitation allows one pending
# invitation per user and trip; ON CONFLICT turns a second one into 0 rows.
INVITE = """
INSERT INTO trip_invitations (trip_id, invited_user_id, invited_by)
SELECT t.trip_id, u.user_id, %(user_id)s
FROM trips t
JOIN users u ON u.user_id = %(invitee_id)s AND u.is_active
WHERE t.trip_id = %(trip_id)s AND t.status = 'active'
  AND EXISTS (SELECT 1 FROM trip_members m
              WHERE m.trip_id = t.trip_id AND m.user_id = %(user_id)s
                AND m.member_role = 'organizer')
  AND NOT EXISTS (SELECT 1 FROM trip_members m
                  WHERE m.trip_id = t.trip_id AND m.user_id = u.user_id)
ON CONFLICT (trip_id, invited_user_id) WHERE status = 'pending' DO NOTHING
RETURNING invitation_id
"""

# Accept: one statement answers the invitation and adds the member; the CTE
# passes on only the row it really changed, so a second click adds nobody.
ACCEPT = """
WITH accepted AS (
    UPDATE trip_invitations i
    SET status = 'accepted', responded_at = CURRENT_TIMESTAMP
    FROM trips t
    WHERE i.invitation_id = %(invitation_id)s
      AND i.invited_user_id = %(user_id)s
      AND i.status = 'pending'
      AND t.trip_id = i.trip_id AND t.status = 'active'
    RETURNING i.trip_id, i.invited_user_id, i.invited_by, t.name
)
INSERT INTO trip_members (trip_id, user_id, member_role)
SELECT trip_id, invited_user_id, 'member' FROM accepted
RETURNING trip_id, (SELECT invited_by FROM accepted) AS invited_by,
          (SELECT name FROM accepted) AS trip_name
"""

DECLINE = """
UPDATE trip_invitations i
SET status = 'declined', responded_at = CURRENT_TIMESTAMP
FROM trips t
WHERE i.invitation_id = %(invitation_id)s AND i.invited_user_id = %(user_id)s
  AND i.status = 'pending' AND t.trip_id = i.trip_id
RETURNING i.trip_id, i.invited_by, t.name AS trip_name
"""

CANCEL = """
UPDATE trip_invitations i
SET status = 'cancelled', responded_at = CURRENT_TIMESTAMP
WHERE i.invitation_id = %(invitation_id)s AND i.trip_id = %(trip_id)s
  AND i.status = 'pending'
  AND EXISTS (SELECT 1 FROM trip_members m
              WHERE m.trip_id = i.trip_id AND m.user_id = %(user_id)s
                AND m.member_role = 'organizer')
RETURNING i.invitation_id
"""

PROMOTE = """
UPDATE trip_members m
SET member_role = 'organizer'
WHERE m.trip_id = %(trip_id)s AND m.user_id = %(member_id)s AND m.member_role = 'member'
  AND EXISTS (SELECT 1 FROM trip_members o
              WHERE o.trip_id = m.trip_id AND o.user_id = %(user_id)s
                AND o.member_role = 'organizer')
RETURNING m.user_id
"""

# Step down: allowed only while another organizer stays in the trip (FR-10).
DEMOTE = """
UPDATE trip_members m
SET member_role = 'member'
WHERE m.trip_id = %(trip_id)s AND m.user_id = %(member_id)s AND m.member_role = 'organizer'
  AND EXISTS (SELECT 1 FROM trip_members o
              WHERE o.trip_id = m.trip_id AND o.user_id = %(user_id)s
                AND o.member_role = 'organizer')
  AND EXISTS (SELECT 1 FROM trip_members o
              WHERE o.trip_id = m.trip_id AND o.user_id <> m.user_id
                AND o.member_role = 'organizer')
RETURNING m.user_id
"""

MEMBER_STATE = f"""
SELECT m.user_id, m.member_role, u.full_name,
       ROUND({BALANCE.format(m='m')}, 2) AS balance,
       (SELECT COUNT(*) FROM payments p
        WHERE p.trip_id = m.trip_id AND p.status = 'pending'
          AND %(member_id)s IN (p.payer_id, p.receiver_id))      AS pending_payments,
       m.member_role = 'organizer'
       AND NOT EXISTS (SELECT 1 FROM trip_members o
                       WHERE o.trip_id = m.trip_id AND o.user_id <> m.user_id
                         AND o.member_role = 'organizer') AS sole_organizer
FROM trip_members m
JOIN users u ON u.user_id = m.user_id
WHERE m.trip_id = %(trip_id)s AND m.user_id = %(member_id)s
"""

# Leaving (or being removed) needs a zero balance and no unanswered payment, and
# must not take away the last organizer; the member's activity participations
# go in the same transaction.
PARTICIPATIONS_DELETE = """
DELETE FROM activity_participants p
USING activities a
WHERE a.activity_id = p.activity_id AND a.trip_id = %(trip_id)s
  AND p.user_id = %(member_id)s
"""

MEMBER_DELETE = f"""
DELETE FROM trip_members m
WHERE m.trip_id = %(trip_id)s AND m.user_id = %(member_id)s
  AND NOT (m.member_role = 'organizer'
           AND NOT EXISTS (SELECT 1 FROM trip_members o
                           WHERE o.trip_id = m.trip_id AND o.user_id <> m.user_id
                             AND o.member_role = 'organizer'))
  AND ABS({BALANCE.format(m='m')}) < 0.01
  AND NOT EXISTS (SELECT 1 FROM payments p
                  WHERE p.trip_id = m.trip_id AND p.status = 'pending'
                    AND m.user_id IN (p.payer_id, p.receiver_id))
RETURNING m.user_id
"""

CURRENCIES = "SELECT currency_code, name, symbol FROM currencies ORDER BY currency_code"

IS_MEMBER = "SELECT 1 FROM trip_members WHERE trip_id = %(trip_id)s AND user_id = %(member_id)s"

# IANA zone names for the stop form (Region/City only, no abbreviations).
TIME_ZONES = """
SELECT name FROM pg_timezone_names
WHERE name ~ '^(Africa|America|Asia|Atlantic|Australia|Europe|Indian|Pacific)/[A-Za-z_/-]+$'
ORDER BY name
"""

USER_BY_EMAIL = """
SELECT user_id, full_name, is_active FROM users WHERE email = %(email)s
"""
