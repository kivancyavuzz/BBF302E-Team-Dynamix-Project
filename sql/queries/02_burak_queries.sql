-- Team Dynamix - BBF 302E
-- Owner: Burak Ceylan
-- Complex queries planned in Milestone 2 (Section 9): Q-08, Q-09
-- plus the invitation overview of a trip (FR-09).
--
-- Run: psql -U postgres -d team_dynamix -f sql/queries/02_burak_queries.sql
-- In Flask, :user_id / :'city' / :trip_id become psycopg2 %s placeholders.

\set ON_ERROR_STOP on
\pset footer off

-- Demo parameters: the demo user (ID 3) and the most-invited trip.
\set user_id 3
SELECT trip_id FROM trip_invitations GROUP BY trip_id
ORDER BY COUNT(*) DESC, trip_id LIMIT 1 \gset
\echo 'user_id =' :user_id ', trip_id =' :trip_id

-- ---------------------------------------------------------------------
-- Q-08  Trip list / dashboard of a user (FR-07)
-- JOIN with the user's memberships; CASE derives the phase from the dates
-- (it is not stored); correlated subqueries count the members, add up the
-- expenses in the trip's base currency, build the route and find the next
-- activity; an optional EXISTS filter keeps trips that visit a given city.
-- "Today" and "now" are the trip's local clock (trip_local_now), so a trip
-- in Tokyo starts and ends on the Tokyo calendar, not on the server's.
-- ---------------------------------------------------------------------
\echo '\nQ-08 Trips of the user (all)'
\set city ''
SELECT t.trip_id,
       t.name,
       t.start_date,
       t.end_date,
       m.member_role AS my_role,
       CASE WHEN t.status = 'archived'           THEN 'archived'
            WHEN t.start_date > lt.today          THEN 'upcoming'
            WHEN t.end_date   < lt.today          THEN 'past'
            ELSE 'ongoing' END                    AS phase,
       (SELECT COUNT(*) FROM trip_members m2
        WHERE m2.trip_id = t.trip_id)            AS members,
       (SELECT string_agg(d.city, ' → ' ORDER BY d.stop_order)
        FROM trip_destinations d
        WHERE d.trip_id = t.trip_id)             AS route,
       lt.tz                                     AS local_time_zone,
       t.base_currency,
       COALESCE((SELECT ROUND(SUM(e.amount * e.exchange_rate), 2)
                 FROM expenses e
                 WHERE e.trip_id = t.trip_id), 0) AS total_spent,
       (SELECT a.title || ' (' || a.activity_date || COALESCE(' ' || to_char(a.start_time, 'HH24:MI'), '') || ')'
        FROM activities a
        WHERE a.trip_id = t.trip_id
          AND (a.activity_date > lt.today
               OR (a.activity_date = lt.today
                   AND COALESCE(a.start_time, '23:59') >= lt.now_local::time))
        ORDER BY a.activity_date, a.start_time NULLS LAST
        LIMIT 1)                                  AS next_activity
FROM trips t
JOIN trip_members m ON m.trip_id = t.trip_id AND m.user_id = :user_id
CROSS JOIN LATERAL (SELECT trip_local_now(t.trip_id)            AS now_local,
                           trip_local_now(t.trip_id)::date      AS today,
                           trip_timezone(t.trip_id, CURRENT_DATE) AS tz) lt
WHERE (:'city' = ''
       OR EXISTS (SELECT 1 FROM trip_destinations d
                  WHERE d.trip_id = t.trip_id AND d.city ILIKE :'city'))
ORDER BY CASE WHEN t.status = 'archived' THEN 1 ELSE 0 END,   -- archived trips last
         ABS(t.start_date - lt.today);                         -- then the nearest first

-- The same query with the destination filter: only trips that visit Paris.
\echo '\nQ-08 Trips of the user that visit Paris'
\set city 'Paris'
SELECT t.trip_id, t.name, t.start_date, t.end_date,
       (SELECT string_agg(d.city, ' → ' ORDER BY d.stop_order)
        FROM trip_destinations d WHERE d.trip_id = t.trip_id) AS route
FROM trips t
JOIN trip_members m ON m.trip_id = t.trip_id AND m.user_id = :user_id
WHERE (:'city' = ''
       OR EXISTS (SELECT 1 FROM trip_destinations d
                  WHERE d.trip_id = t.trip_id AND d.city ILIKE :'city'))
ORDER BY t.start_date;

-- ---------------------------------------------------------------------
-- Q-09  Sole organizers of trips (FR-03, FR-10)
-- NOT EXISTS: an organizer of an active trip with no other organizer in the
-- same trip. Such a user may not leave the trip, be demoted or deactivate
-- the account until another member is promoted.
-- ---------------------------------------------------------------------
\echo '\nQ-09 Sole organizers of active trips'
SELECT t.trip_id, t.name, t.start_date,
       u.user_id, u.full_name AS sole_organizer,
       (SELECT COUNT(*) FROM trip_members m2 WHERE m2.trip_id = t.trip_id) AS members
FROM trip_members m
JOIN trips t ON t.trip_id = m.trip_id
JOIN users u ON u.user_id = m.user_id
WHERE m.member_role = 'organizer'
  AND t.status = 'active'
  AND NOT EXISTS (SELECT 1 FROM trip_members o
                  WHERE o.trip_id = m.trip_id
                    AND o.user_id <> m.user_id
                    AND o.member_role = 'organizer')
ORDER BY t.start_date;

-- The check Flask runs before "leave trip" / "deactivate account":
-- the active trips in which this user is the only organizer (no rows = allowed).
\echo '\nQ-09 Is the user a sole organizer anywhere? (no rows = may leave / deactivate)'
SELECT t.trip_id, t.name
FROM trip_members m
JOIN trips t ON t.trip_id = m.trip_id
WHERE m.user_id = :user_id
  AND m.member_role = 'organizer'
  AND t.status = 'active'
  AND NOT EXISTS (SELECT 1 FROM trip_members o
                  WHERE o.trip_id = m.trip_id
                    AND o.user_id <> m.user_id
                    AND o.member_role = 'organizer');

-- ---------------------------------------------------------------------
-- Invitation overview of a trip (FR-09)
-- LEFT JOIN + COUNT ... FILTER per status, the share of answered
-- invitations that were accepted, and the average answer time.
-- ---------------------------------------------------------------------
\echo '\nInvitation overview of the trip'
SELECT t.name,
       COUNT(i.invitation_id)                                 AS sent,
       COUNT(*) FILTER (WHERE i.status = 'accepted')          AS accepted,
       COUNT(*) FILTER (WHERE i.status = 'declined')          AS declined,
       COUNT(*) FILTER (WHERE i.status = 'pending')           AS pending,
       COUNT(*) FILTER (WHERE i.status = 'cancelled')         AS cancelled,
       ROUND(100.0 * COUNT(*) FILTER (WHERE i.status = 'accepted')
             / NULLIF(COUNT(*) FILTER (WHERE i.status IN ('accepted', 'declined')), 0), 1)
                                                              AS accept_rate_pct,
       justify_hours(date_trunc('minute', AVG(i.responded_at - i.sent_at)))
                                                              AS avg_answer_time
FROM trips t
LEFT JOIN trip_invitations i ON i.trip_id = t.trip_id
WHERE t.trip_id = :trip_id
GROUP BY t.trip_id, t.name;

-- ---------------------------------------------------------------------
-- Local clock of every stop of a trip (time-zone feedback, Milestone 3)
-- The same moment, now(), shown in each stop's own time zone with
-- AT TIME ZONE; the offset to Istanbul is the difference of the two.
-- ---------------------------------------------------------------------
\echo '\nLocal time at every stop of the trips that cross time zones'
SELECT t.name, d.stop_order, d.city, d.timezone,
       to_char(now() AT TIME ZONE d.timezone, 'YYYY-MM-DD HH24:MI') AS local_now,
       (now() AT TIME ZONE d.timezone) - (now() AT TIME ZONE 'Europe/Istanbul')
                                                                     AS offset_to_istanbul
FROM trip_destinations d
JOIN trips t ON t.trip_id = d.trip_id
WHERE d.timezone <> 'Europe/Istanbul'
  AND d.timezone IN ('Asia/Tokyo', 'America/Vancouver', 'America/Edmonton', 'America/New_York')
ORDER BY t.start_date, d.stop_order;
