-- Team Dynamix - BBF 302E
-- Owner: Burak Ceylan
-- Raw SQL CRUD operations for: trips, trip_destinations, trip_invitations, trip_members
-- (FR-06 - FR-10)
--
-- Demo: psql -U postgres -d team_dynamix -f sql/crud/02_burak_trips_crud.sql
-- Everything runs inside one transaction that is ROLLED BACK at the end,
-- so the demo can be repeated and leaves the sample data unchanged.
-- Needs the sample data of 01 and 02.
--
-- In Flask the same statements are sent with psycopg2 placeholders, e.g.
--   cur.execute("INSERT INTO trips (...) VALUES (%s, %s, ...) RETURNING trip_id", (...))
-- Values below come from psql variables (:organizer_id, :new_trip_id, ...) instead.

\set ON_ERROR_STOP on
\pset footer off

BEGIN;

-- Demo users: the demo account plans a trip and invites two active users who
-- are not in any trip that overlaps the new trip's dates.
SELECT 3 AS organizer_id \gset
SELECT MIN(u.user_id) AS friend_id, MAX(u.user_id) AS other_friend_id
FROM (SELECT user_id FROM users
      WHERE is_active AND system_role = 'user' AND user_id <> :organizer_id
        AND NOT EXISTS (SELECT 1 FROM trip_members m JOIN trips t USING (trip_id)
                        WHERE m.user_id = users.user_id
                          AND t.start_date <= DATE '2027-05-23'
                          AND t.end_date   >= DATE '2027-05-20')
      ORDER BY user_id LIMIT 2) u \gset
\echo 'Demo organizer:' :organizer_id ' invited users:' :friend_id ',' :other_friend_id

-- =====================================================================
-- trips (FR-06, FR-07)
-- =====================================================================

-- CREATE (FR-06): one transaction inserts the trip and makes its creator
-- the first organizer. If the second INSERT fails, the trip is not kept either.
INSERT INTO trips (name, description, start_date, end_date, base_currency, created_by)
VALUES ('Cappadocia Spring Weekend', 'Balloons, valleys and cave hotels',
        DATE '2027-05-20', DATE '2027-05-23', 'TRY', :organizer_id)
RETURNING trip_id \gset new_
INSERT INTO trip_members (trip_id, user_id, member_role)
VALUES (:new_trip_id, :organizer_id, 'organizer');
\echo 'CREATE trip ->' :new_trip_id

-- READ (FR-07): the trip with its creator and member count.
SELECT t.trip_id, t.name, t.start_date, t.end_date, t.base_currency, t.status,
       u.full_name AS created_by,
       (SELECT COUNT(*) FROM trip_members m WHERE m.trip_id = t.trip_id) AS members
FROM trips t
JOIN users u ON u.user_id = t.created_by
WHERE t.trip_id = :new_trip_id;

-- UPDATE (FR-07): only an organizer of the trip may edit it, archived trips
-- are read-only, nothing of the trip (stops, activities, reservations,
-- expenses) may fall outside the new dates, and the base currency stays fixed
-- once money is recorded - all rules are part of the WHERE clause, as in Flask.
UPDATE trips t
SET end_date = DATE '2027-05-24', description = 'Balloons, valleys, cave hotels and a Turkish bath'
WHERE t.trip_id = :new_trip_id
  AND t.status = 'active'
  AND EXISTS (SELECT 1 FROM trip_members m
              WHERE m.trip_id = t.trip_id AND m.user_id = :organizer_id
                AND m.member_role = 'organizer')
  AND NOT EXISTS (SELECT 1 FROM trip_destinations d
                  WHERE d.trip_id = t.trip_id
                    AND (d.arrival_date < t.start_date OR d.departure_date > DATE '2027-05-24'))
  AND NOT EXISTS (SELECT 1 FROM activities a
                  WHERE a.trip_id = t.trip_id
                    AND a.activity_date NOT BETWEEN t.start_date AND DATE '2027-05-24')
  AND NOT EXISTS (SELECT 1 FROM reservations r
                  WHERE r.trip_id = t.trip_id
                    AND r.start_datetime::date NOT BETWEEN t.start_date AND DATE '2027-05-24')
  AND NOT EXISTS (SELECT 1 FROM expenses e
                  WHERE e.trip_id = t.trip_id
                    AND e.expense_date NOT BETWEEN t.start_date AND DATE '2027-05-24')
RETURNING trip_id, start_date, end_date, description;

-- UPDATE with a CHECK: an end date before the start date is rejected by
-- CHECK (end_date >= start_date). The savepoint keeps the demo transaction alive.
SAVEPOINT bad_dates;
\set ON_ERROR_STOP off
UPDATE trips SET end_date = DATE '2027-05-01' WHERE trip_id = :new_trip_id;
\set ON_ERROR_STOP on
ROLLBACK TO SAVEPOINT bad_dates;

-- =====================================================================
-- trip_destinations (FR-08)
-- =====================================================================

-- CREATE: the organizer adds three ordered stops, each with the IANA time
-- zone of its city. INSERT ... SELECT keeps only stops whose dates lie inside
-- the trip (a rule over two tables, so it cannot be a CHECK).
INSERT INTO trip_destinations (trip_id, city, country, timezone, arrival_date, departure_date, stop_order)
SELECT t.trip_id, v.city, v.country, v.timezone, v.arrival, v.departure, v.stop_order
FROM trips t
CROSS JOIN (VALUES ('Göreme',   'Türkiye', 'Europe/Istanbul', DATE '2027-05-20', DATE '2027-05-22', 1),
                   ('Ürgüp',    'Türkiye', 'Europe/Istanbul', DATE '2027-05-22', DATE '2027-05-23', 2),
                   ('Nevşehir', 'Türkiye', 'Europe/Istanbul', DATE '2027-05-23', DATE '2027-05-24', 3),
                   ('Tokyo',    'Japan',   'Asia/Tokyo',      DATE '2027-06-01', DATE '2027-06-03', 4))
     AS v (city, country, timezone, arrival, departure, stop_order)
WHERE t.trip_id = :new_trip_id
  AND v.arrival >= t.start_date AND v.departure <= t.end_date   -- Tokyo is after the trip: not inserted
RETURNING stop_order, city, timezone;

-- CREATE with a CHECK: an unknown or ambiguous time zone is rejected by
-- CHECK (is_valid_timezone(timezone)).
SAVEPOINT bad_zone;
\set ON_ERROR_STOP off
INSERT INTO trip_destinations (trip_id, city, country, timezone, arrival_date, departure_date, stop_order)
VALUES (:new_trip_id, 'Avanos', 'Türkiye', 'GMT+3', DATE '2027-05-23', DATE '2027-05-24', 9);
\set ON_ERROR_STOP on
ROLLBACK TO SAVEPOINT bad_zone;

-- READ: the route of the trip in stop order, with the nights at each stop and
-- the local time there right now (AT TIME ZONE turns the moment into wall time).
SELECT stop_order, city, country, timezone, arrival_date, departure_date,
       departure_date - arrival_date AS nights,
       to_char(now() AT TIME ZONE timezone, 'HH24:MI') AS local_time_now
FROM trip_destinations
WHERE trip_id = :new_trip_id
ORDER BY stop_order;

-- UPDATE (reorder): swap stops 2 and 3. UNIQUE (trip_id, stop_order) is checked
-- after every row, so a direct swap would collide; the stops are first moved out
-- of the way (+100), then given their final numbers - in the same transaction.
UPDATE trip_destinations SET stop_order = stop_order + 100
WHERE trip_id = :new_trip_id AND stop_order IN (2, 3);
UPDATE trip_destinations
SET stop_order = CASE stop_order WHEN 102 THEN 3 WHEN 103 THEN 2 END,
    arrival_date   = CASE stop_order WHEN 102 THEN DATE '2027-05-23' ELSE DATE '2027-05-22' END,
    departure_date = CASE stop_order WHEN 102 THEN DATE '2027-05-24' ELSE DATE '2027-05-23' END
WHERE trip_id = :new_trip_id AND stop_order IN (102, 103)
RETURNING stop_order, city, arrival_date, departure_date;

-- DELETE: remove the last stop.
DELETE FROM trip_destinations
WHERE trip_id = :new_trip_id AND stop_order = 3
RETURNING city;

-- =====================================================================
-- trip_invitations (FR-09)
-- =====================================================================

-- CREATE: the organizer invites two registered users. Only an organizer of
-- the trip may invite (INSERT ... SELECT with the role check), and the
-- invitee gets an in-app notification in the same transaction.
INSERT INTO trip_invitations (trip_id, invited_user_id, invited_by)
SELECT :new_trip_id, u.user_id, :organizer_id
FROM users u
WHERE u.user_id IN (:friend_id, :other_friend_id) AND u.is_active
  AND EXISTS (SELECT 1 FROM trip_members m
              WHERE m.trip_id = :new_trip_id AND m.user_id = :organizer_id
                AND m.member_role = 'organizer')
  AND NOT EXISTS (SELECT 1 FROM trip_members m              -- not a member already
                  WHERE m.trip_id = :new_trip_id AND m.user_id = u.user_id)
RETURNING invitation_id, invited_user_id, status;

INSERT INTO notifications (user_id, trip_id, notif_type, message)
SELECT i.invited_user_id, i.trip_id, 'invitation', 'You are invited to "Cappadocia Spring Weekend".'
FROM trip_invitations i
WHERE i.trip_id = :new_trip_id AND i.status = 'pending';

-- CREATE again: a second pending invitation for the same user and trip is
-- blocked by the partial UNIQUE index uq_one_pending_invitation. ON CONFLICT
-- with the index's condition turns it into "do nothing" (0 rows).
INSERT INTO trip_invitations (trip_id, invited_user_id, invited_by)
VALUES (:new_trip_id, :friend_id, :organizer_id)
ON CONFLICT (trip_id, invited_user_id) WHERE status = 'pending' DO NOTHING
RETURNING invitation_id;

-- READ: the user's open invitations (shown after login).
SELECT i.invitation_id, t.name AS trip, t.start_date, u.full_name AS invited_by, i.sent_at
FROM trip_invitations i
JOIN trips t ON t.trip_id = i.trip_id
JOIN users u ON u.user_id = i.invited_by
WHERE i.invited_user_id = :friend_id AND i.status = 'pending'
ORDER BY i.sent_at;

-- UPDATE (accept): one statement answers the invitation and adds the member.
-- The data-modifying CTE feeds the INSERT only with the row it really changed,
-- so a second click (status is no longer 'pending') adds nobody.
WITH accepted AS (
    UPDATE trip_invitations
    SET status = 'accepted', responded_at = CURRENT_TIMESTAMP
    WHERE trip_id = :new_trip_id AND invited_user_id = :friend_id AND status = 'pending'
    RETURNING trip_id, invited_user_id
)
INSERT INTO trip_members (trip_id, user_id, member_role)
SELECT trip_id, invited_user_id, 'member' FROM accepted
RETURNING trip_id, user_id, member_role;

-- UPDATE (cancel): an organizer withdraws the other, unanswered invitation.
UPDATE trip_invitations i
SET status = 'cancelled', responded_at = CURRENT_TIMESTAMP
WHERE i.trip_id = :new_trip_id AND i.invited_user_id = :other_friend_id AND i.status = 'pending'
  AND EXISTS (SELECT 1 FROM trip_members m
              WHERE m.trip_id = i.trip_id AND m.user_id = :organizer_id
                AND m.member_role = 'organizer')
RETURNING invitation_id, status;

-- =====================================================================
-- trip_members (FR-10)
-- =====================================================================

-- READ: members of the trip with their role, organizers first.
SELECT u.full_name, m.member_role, m.joined_at::date AS joined
FROM trip_members m
JOIN users u ON u.user_id = m.user_id
WHERE m.trip_id = :new_trip_id
ORDER BY m.member_role DESC, m.joined_at;

-- UPDATE: an organizer promotes the new member to co-organizer.
UPDATE trip_members m
SET member_role = 'organizer'
WHERE m.trip_id = :new_trip_id AND m.user_id = :friend_id
  AND EXISTS (SELECT 1 FROM trip_members o
              WHERE o.trip_id = m.trip_id AND o.user_id = :organizer_id
                AND o.member_role = 'organizer')
RETURNING user_id, member_role;

-- Concurrency (TA question): two organizers who leave or step down at the same
-- moment would each still see the other one and both succeed, leaving the trip
-- with no organizer (write skew). Every change of roles or membership therefore
-- first locks the trip row; the second transaction waits, then sees the first
-- one's change and its NOT EXISTS / EXISTS check fails (0 rows).
SELECT trip_id FROM trips WHERE trip_id = :new_trip_id FOR UPDATE;

-- UPDATE: the creator steps down to member. Allowed only while another
-- organizer stays in the trip (FR-10: a trip always keeps an organizer).
UPDATE trip_members m
SET member_role = 'member'
WHERE m.trip_id = :new_trip_id AND m.user_id = :organizer_id
  AND EXISTS (SELECT 1 FROM trip_members o
              WHERE o.trip_id = m.trip_id AND o.user_id <> m.user_id
                AND o.member_role = 'organizer')
RETURNING user_id, member_role;

-- DELETE (leave the trip, FR-10): allowed only when the member is not the sole
-- organizer, has a zero balance (paid - owed + sent - received, rounded to the
-- cent: |balance| < 0.01) and no payment that still waits for an answer.
-- The member's activity participations are removed in the same transaction.
DELETE FROM activity_participants p
USING activities a
WHERE a.activity_id = p.activity_id AND a.trip_id = :new_trip_id
  AND p.user_id = :organizer_id;
DELETE FROM trip_members m
WHERE m.trip_id = :new_trip_id AND m.user_id = :organizer_id
  AND NOT (m.member_role = 'organizer'
           AND NOT EXISTS (SELECT 1 FROM trip_members o
                           WHERE o.trip_id = m.trip_id AND o.user_id <> m.user_id
                             AND o.member_role = 'organizer'))
  AND ABS(COALESCE((SELECT SUM(e.amount * e.exchange_rate) FROM expenses e
                    WHERE e.trip_id = m.trip_id AND e.paid_by = m.user_id), 0)
        - COALESCE((SELECT SUM(s.share_amount * e.exchange_rate) FROM expense_shares s
                    JOIN expenses e ON e.expense_id = s.expense_id
                    WHERE e.trip_id = m.trip_id AND s.user_id = m.user_id), 0)
        + COALESCE((SELECT SUM(p.amount * p.exchange_rate) FROM payments p
                    WHERE p.trip_id = m.trip_id AND p.payer_id = m.user_id
                      AND p.status = 'confirmed'), 0)
        - COALESCE((SELECT SUM(p.amount * p.exchange_rate) FROM payments p
                    WHERE p.trip_id = m.trip_id AND p.receiver_id = m.user_id
                      AND p.status = 'confirmed'), 0)) < 0.01
  AND NOT EXISTS (SELECT 1 FROM payments p
                  WHERE p.trip_id = m.trip_id AND p.status = 'pending'
                    AND m.user_id IN (p.payer_id, p.receiver_id))
RETURNING trip_id, user_id;

-- =====================================================================
-- trips: archive and delete (FR-07)
-- =====================================================================

-- UPDATE (archive): a past trip of the sample data is archived. The CHECK
-- (status = 'active' OR archived_at IS NOT NULL) requires the archive time.
-- An archived trip is read-only, so its open invitations are cancelled with it.
SELECT MIN(trip_id) AS archive_trip_id FROM trips
WHERE status = 'active' AND end_date < CURRENT_DATE \gset
UPDATE trips
SET status = 'archived', archived_at = CURRENT_TIMESTAMP
WHERE trip_id = :archive_trip_id AND status = 'active'
RETURNING trip_id, name, status, archived_at;
UPDATE trip_invitations
SET status = 'cancelled', responded_at = CURRENT_TIMESTAMP
WHERE trip_id = :archive_trip_id AND status = 'pending'
RETURNING invitation_id, status;

-- DELETE: the new trip has no expenses or payments, so it can be deleted;
-- ON DELETE CASCADE removes its stops, members and invitations, and its
-- notifications. A trip with expenses or payments is refused by
-- ON DELETE RESTRICT - the NOT EXISTS checks show the same rule in the query.
DELETE FROM trips t
WHERE t.trip_id = :new_trip_id
  AND NOT EXISTS (SELECT 1 FROM expenses e WHERE e.trip_id = t.trip_id)
  AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.trip_id = t.trip_id)
RETURNING trip_id, name;

SELECT (SELECT COUNT(*) FROM trip_destinations WHERE trip_id = :new_trip_id) AS stops_left,
       (SELECT COUNT(*) FROM trip_members      WHERE trip_id = :new_trip_id) AS members_left,
       (SELECT COUNT(*) FROM trip_invitations  WHERE trip_id = :new_trip_id) AS invitations_left;

ROLLBACK;
\echo 'Demo finished - all changes rolled back.'
