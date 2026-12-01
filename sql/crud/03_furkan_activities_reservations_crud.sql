-- Team Dynamix - BBF 302E
-- Owner: Furkan Özkan
-- Raw SQL CRUD operations for: activities, activity_participants, reservations
-- (FR-11, FR-12, FR-14, FR-15)
--
-- Demo: psql -U postgres -d team_dynamix -f sql/crud/03_furkan_activities_reservations_crud.sql
-- Everything runs inside one transaction that is ROLLED BACK at the end,
-- so the demo can be repeated and leaves the sample data unchanged.
--
-- In Flask the same statements are sent with psycopg2 placeholders, e.g.
--   cur.execute("INSERT INTO activities (...) VALUES (%s, %s, ...) RETURNING activity_id", (...))
-- Values below come from psql variables (:trip_id, :user_id, ...) instead.

\set ON_ERROR_STOP on
\pset footer off

BEGIN;

-- Pick a trip and two of its members for the demo.
SELECT trip_id, start_date FROM trips ORDER BY trip_id LIMIT 1 \gset
SELECT MIN(user_id) AS user_id, MAX(user_id) AS other_user_id
FROM trip_members WHERE trip_id = :trip_id \gset
SELECT COALESCE((SELECT activity_type_id FROM activity_types WHERE name ILIKE 'Tour' LIMIT 1),
                (SELECT MIN(activity_type_id) FROM activity_types)) AS type_id \gset
\echo 'Demo trip:' :trip_id ' user:' :user_id ' other member:' :other_user_id

-- =====================================================================
-- activities (FR-11)
-- =====================================================================

-- CREATE: a member adds an activity to the trip
INSERT INTO activities (trip_id, activity_type_id, created_by, title, activity_date,
                        start_time, end_time, location, est_cost_per_person, notes)
VALUES (:trip_id, :type_id, :user_id, 'Sunset boat tour', DATE :'start_date' + 1,
        '17:00', '19:00', 'Harbour pier', 22.50, 'Bring a jacket')
RETURNING activity_id \gset new_
\echo 'CREATE activity ->' :new_activity_id

-- READ: activities of the trip with their type, creator and head-count
SELECT a.activity_id, a.activity_date, a.start_time, a.end_time, a.title,
       t.name AS type, u.full_name AS created_by,
       COUNT(p.user_id) FILTER (WHERE p.status = 'going') AS going
FROM activities a
JOIN activity_types t ON t.activity_type_id = a.activity_type_id
JOIN users u          ON u.user_id = a.created_by
LEFT JOIN activity_participants p ON p.activity_id = a.activity_id
WHERE a.trip_id = :trip_id
GROUP BY a.activity_id, t.name, u.full_name
ORDER BY a.activity_date, a.start_time
LIMIT 6;

-- UPDATE: only the creator (or a trip organizer) may edit - checked in the WHERE clause
UPDATE activities a
SET start_time = '17:30', end_time = '19:30', est_cost_per_person = 25.00
WHERE a.activity_id = :new_activity_id
  AND (a.created_by = :user_id
       OR EXISTS (SELECT 1 FROM trip_members m
                  WHERE m.trip_id = a.trip_id AND m.user_id = :user_id
                    AND m.member_role = 'organizer'))
RETURNING activity_id, title, start_time, end_time, est_cost_per_person;

-- =====================================================================
-- activity_participants (FR-12)
-- =====================================================================

-- CREATE / UPDATE in one statement (upsert): a member sets their participation
INSERT INTO activity_participants (activity_id, user_id, status)
VALUES (:new_activity_id, :user_id, 'going'),
       (:new_activity_id, :other_user_id, 'maybe')
ON CONFLICT (activity_id, user_id)
DO UPDATE SET status = EXCLUDED.status, updated_at = CURRENT_TIMESTAMP;

-- UPDATE: the other member changes their mind
INSERT INTO activity_participants (activity_id, user_id, status)
VALUES (:new_activity_id, :other_user_id, 'going')
ON CONFLICT (activity_id, user_id)
DO UPDATE SET status = EXCLUDED.status, updated_at = CURRENT_TIMESTAMP;

-- READ: participant list of the activity
SELECT u.full_name, p.status, p.updated_at
FROM activity_participants p
JOIN users u ON u.user_id = p.user_id
WHERE p.activity_id = :new_activity_id
ORDER BY p.status, u.full_name;

-- DELETE: a member removes their answer
DELETE FROM activity_participants
WHERE activity_id = :new_activity_id AND user_id = :other_user_id
RETURNING activity_id, user_id;

-- =====================================================================
-- reservations (FR-14, FR-15)
-- =====================================================================

-- CREATE: a reservation linked to the new activity
INSERT INTO reservations (trip_id, activity_id, created_by, reservation_type, provider,
                          confirmation_code, start_datetime, end_datetime, address,
                          cost, currency_code, status)
SELECT :trip_id, :new_activity_id, :user_id, 'ticket', 'Blue Bay Boats',
       NULL, DATE :'start_date' + 1 + TIME '17:30', DATE :'start_date' + 1 + TIME '19:30',
       'Harbour pier', 90.00, t.base_currency, 'pending'
FROM trips t WHERE t.trip_id = :trip_id
RETURNING reservation_id \gset new_
\echo 'CREATE reservation ->' :new_reservation_id

-- READ: reservations of the trip, filtered by status, with the linked activity
SELECT r.reservation_id, r.reservation_type, r.provider, r.start_datetime,
       r.cost, r.currency_code, r.status, a.title AS linked_activity
FROM reservations r
LEFT JOIN activities a ON a.activity_id = r.activity_id
WHERE r.trip_id = :trip_id AND r.status IN ('pending', 'confirmed')
ORDER BY r.start_datetime;

-- UPDATE: the booking is confirmed (only by its creator or an organizer)
UPDATE reservations r
SET status = 'confirmed', confirmation_code = 'BB-20417', updated_at = CURRENT_TIMESTAMP
WHERE r.reservation_id = :new_reservation_id
  AND (r.created_by = :user_id
       OR EXISTS (SELECT 1 FROM trip_members m
                  WHERE m.trip_id = r.trip_id AND m.user_id = :user_id
                    AND m.member_role = 'organizer'))
RETURNING reservation_id, status, confirmation_code;

-- DELETE: deleting the activity removes its participations (ON DELETE CASCADE)
-- but keeps the reservation and only clears its link (ON DELETE SET NULL) - FR-11
DELETE FROM activities WHERE activity_id = :new_activity_id;
SELECT (SELECT COUNT(*) FROM activity_participants WHERE activity_id = :new_activity_id) AS participations_left,
       r.reservation_id, r.activity_id AS link_after_delete
FROM reservations r WHERE r.reservation_id = :new_reservation_id;

-- DELETE: the reservation itself
DELETE FROM reservations WHERE reservation_id = :new_reservation_id
RETURNING reservation_id;

ROLLBACK;
\echo 'Demo finished - all changes rolled back.'
