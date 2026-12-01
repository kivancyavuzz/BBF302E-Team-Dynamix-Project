-- Team Dynamix - BBF 302E
-- Owner: Furkan Özkan
-- Complex queries planned in Milestone 2 (Section 9): Q-05, Q-06, Q-07
-- plus the itinerary query used by FR-13.
--
-- Run: psql -U postgres -d team_dynamix -f sql/queries/03_furkan_queries.sql
-- In Flask, :trip_id / :user_id become psycopg2 %s placeholders.

\set ON_ERROR_STOP on
\pset footer off

-- Demo parameters: the first trip, and the member with the most overlapping activities.
SELECT trip_id FROM trips ORDER BY trip_id LIMIT 1 \gset
SELECT p.user_id
FROM activity_participants p JOIN activities a USING (activity_id)
WHERE a.trip_id = :trip_id AND p.status <> 'not_going'
GROUP BY p.user_id ORDER BY COUNT(*) DESC, p.user_id LIMIT 1 \gset
\echo 'trip_id =' :trip_id ', user_id =' :user_id

-- ---------------------------------------------------------------------
-- Q-05  Overlapping activities of a member (FR-13)
-- Self-join: two different activities of the same trip on the same day
-- whose time ranges intersect, and the member joins both of them.
-- ---------------------------------------------------------------------
\echo '\nQ-05 Overlapping activities'
SELECT a1.activity_date,
       a1.title AS activity_1, a1.start_time AS start_1, a1.end_time AS end_1,
       a2.title AS activity_2, a2.start_time AS start_2, a2.end_time AS end_2
FROM activities a1
JOIN activities a2
  ON  a2.trip_id = a1.trip_id
  AND a2.activity_date = a1.activity_date
  AND a1.activity_id < a2.activity_id                 -- each pair once
  AND a1.start_time < a2.end_time
  AND a2.start_time < a1.end_time                     -- time ranges overlap
JOIN activity_participants p1
  ON p1.activity_id = a1.activity_id AND p1.user_id = :user_id AND p1.status <> 'not_going'
JOIN activity_participants p2
  ON p2.activity_id = a2.activity_id AND p2.user_id = :user_id AND p2.status <> 'not_going'
WHERE a1.trip_id = :trip_id
ORDER BY a1.activity_date, a1.start_time;

-- ---------------------------------------------------------------------
-- Q-06  Most popular activities: joined by at least half of the members (FR-12)
-- LEFT JOIN + conditional aggregation (FILTER) + HAVING with a subquery.
-- ---------------------------------------------------------------------
\echo '\nQ-06 Most popular activities'
SELECT a.title, t.name AS activity_type, a.activity_date,
       COUNT(*) FILTER (WHERE p.status = 'going')     AS going,
       COUNT(*) FILTER (WHERE p.status = 'maybe')     AS maybe,
       COUNT(*) FILTER (WHERE p.status = 'not_going') AS not_going,
       (SELECT COUNT(*) FROM trip_members m WHERE m.trip_id = a.trip_id) AS members
FROM activities a
JOIN activity_types t ON t.activity_type_id = a.activity_type_id
LEFT JOIN activity_participants p ON p.activity_id = a.activity_id
WHERE a.trip_id = :trip_id
GROUP BY a.activity_id, a.title, t.name, a.activity_date
HAVING COUNT(*) FILTER (WHERE p.status = 'going')
       >= (SELECT COUNT(*) / 2.0 FROM trip_members m WHERE m.trip_id = a.trip_id)
ORDER BY going DESC, a.activity_date
LIMIT 10;

-- ---------------------------------------------------------------------
-- Q-07  Upcoming, non-cancelled reservations not yet converted into an expense (FR-15)
-- Anti-join: LEFT JOIN expenses ... WHERE e.expense_id IS NULL.
-- ---------------------------------------------------------------------
\echo '\nQ-07 Reservations waiting to be converted into an expense'
SELECT r.reservation_id, r.reservation_type, r.provider, r.start_datetime,
       r.cost, r.currency_code, r.status, u.full_name AS created_by
FROM reservations r
JOIN users u          ON u.user_id = r.created_by
LEFT JOIN expenses e  ON e.reservation_id = r.reservation_id
WHERE r.trip_id = :trip_id
  AND r.status <> 'cancelled'
  AND e.expense_id IS NULL
  AND r.start_datetime >= CURRENT_TIMESTAMP
ORDER BY r.start_datetime;

-- ---------------------------------------------------------------------
-- Itinerary (FR-13): activities and reservations of a trip in one timeline.
-- UNION ALL of two differently shaped tables + the member's own status.
-- ---------------------------------------------------------------------
\echo '\nItinerary (FR-13)'
SELECT item_date, item_time, kind, title, my_status
FROM (
    SELECT a.activity_date AS item_date, a.start_time AS item_time, 'activity' AS kind,
           a.title, COALESCE(p.status, '-') AS my_status
    FROM activities a
    LEFT JOIN activity_participants p ON p.activity_id = a.activity_id AND p.user_id = :user_id
    WHERE a.trip_id = :trip_id
    UNION ALL
    SELECT r.start_datetime::date, r.start_datetime::time, 'reservation',
           r.reservation_type || ': ' || r.provider, r.status
    FROM reservations r
    WHERE r.trip_id = :trip_id AND r.status <> 'cancelled'
) timeline
ORDER BY item_date, item_time
LIMIT 15;
