-- Team Dynamix - BBF 302E
-- Owner: Furkan Özkan
-- Sample data for: activities, activity_participants, reservations
--
-- Run AFTER the data of currencies, users, activity_types (01),
-- trips, trip_destinations and trip_members (02):
--   psql -U postgres -d team_dynamix -f sql/data/03_furkan_activities_reservations.sql
--
-- The rows are generated from the trips and members that already exist,
-- so they are always consistent with the rest of the database:
--   * every activity / reservation date lies inside its trip's dates,
--   * creators and participants are always members of the same trip,
--   * activity locations use the trip's destination for that day,
--   * prices are converted to the trip's base currency.

\set ON_ERROR_STOP on

-- Stop with a clear message if the tables this script depends on are empty.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM trips) OR NOT EXISTS (SELECT 1 FROM trip_members)
       OR NOT EXISTS (SELECT 1 FROM activity_types) THEN
        RAISE EXCEPTION 'Load trips, trip_members and activity_types data first.';
    END IF;
END $$;

BEGIN;

-- ---------------------------------------------------------------------------
-- 1) activities: two per trip day (max. 7 days per trip) + one deliberate
--    overlap on the second day, so the overlap query (Q-05) has something to find.
-- ---------------------------------------------------------------------------
WITH catalog (slot, k, type_name, title, start_t, end_t, cost_eur) AS (
    VALUES
    ('day',   0, 'Museum',    'Museum visit',               TIME '09:30', TIME '12:30', 18.00),
    ('day',   1, 'Tour',      'Guided walking tour',        TIME '10:00', TIME '13:00', 25.00),
    ('day',   2, 'Hiking',    'Nature hike',                TIME '08:30', TIME '13:30',  0.00),
    ('day',   3, 'Shopping',  'Local market and shopping',  TIME '11:00', TIME '14:00', 30.00),
    ('night', 0, 'Dinner',    'Group dinner',               TIME '19:30', TIME '22:00', 35.00),
    ('night', 1, 'Nightlife', 'Evening out',                TIME '21:00', TIME '23:59', 20.00),
    ('night', 2, 'Concert',   'Live music night',           TIME '20:00', TIME '22:30', 40.00),
    ('night', 3, 'Dinner',    'Street food tasting',        TIME '18:30', TIME '20:30', 15.00)
),
trip_days AS (
    SELECT t.trip_id, t.base_currency, d::date AS day,
           (d::date - t.start_date) AS day_no
    FROM trips t
    CROSS JOIN LATERAL generate_series(t.start_date, LEAST(t.end_date, t.start_date + 6), INTERVAL '1 day') AS d
    WHERE EXISTS (SELECT 1 FROM trip_members m WHERE m.trip_id = t.trip_id)   -- skip trips without members
),
planned AS (
    SELECT td.*, c.*
    FROM trip_days td
    JOIN catalog c
      ON (c.slot = 'day'   AND c.k = (td.trip_id + td.day_no) % 4)
      OR (c.slot = 'night' AND c.k = (td.trip_id * 3 + td.day_no) % 4)
    UNION ALL
    -- deliberate overlap with the day activity of day 2
    SELECT td.*, 'day', 9, 'Tour', 'Optional photo walk', TIME '11:30', TIME '13:00', 10.00
    FROM trip_days td WHERE td.day_no = 1
)
INSERT INTO activities (trip_id, activity_type_id, created_by, title, activity_date,
                        start_time, end_time, location, est_cost_per_person, notes)
SELECT p.trip_id,
       -- use the type with the matching name; if the names differ, spread over the existing types
       COALESCE((SELECT activity_type_id FROM activity_types WHERE name ILIKE p.type_name LIMIT 1),
                (SELECT activity_type_id FROM activity_types ORDER BY activity_type_id
                 OFFSET (p.k + CASE WHEN p.slot = 'night' THEN 4 ELSE 0 END) % (SELECT COUNT(*) FROM activity_types)
                 LIMIT 1)),
       -- creator: one of the trip members, chosen deterministically
       (SELECT m.user_id FROM trip_members m WHERE m.trip_id = p.trip_id
        ORDER BY m.user_id
        OFFSET (p.day_no + p.k) % (SELECT COUNT(*) FROM trip_members WHERE trip_id = p.trip_id) LIMIT 1),
       p.title || ' – ' || COALESCE(dest.city, 'city centre'),
       p.day, p.start_t, p.end_t,
       COALESCE(dest.city || ', ' || dest.country, 'City centre'),
       -- prices are defined in EUR; if EUR is not in currencies, ~36.80 TRY per EUR is assumed
       ROUND(p.cost_eur * COALESCE((SELECT rate_to_try FROM currencies WHERE currency_code = 'EUR'), 36.80)
                        / (SELECT rate_to_try FROM currencies WHERE currency_code = p.base_currency), 2),
       CASE WHEN p.k = 9 THEN 'Optional – overlaps with the morning programme.' END
FROM planned p
LEFT JOIN LATERAL (
    SELECT city, country FROM trip_destinations d
    WHERE d.trip_id = p.trip_id AND p.day BETWEEN d.arrival_date AND d.departure_date
    ORDER BY d.stop_order LIMIT 1) dest ON TRUE
ORDER BY p.trip_id, p.day, p.start_t;

-- ---------------------------------------------------------------------------
-- 2) activity_participants: every trip member answers for every activity.
--    The creator is always 'going'; others ~70% going, 20% maybe, 10% not going.
-- ---------------------------------------------------------------------------
INSERT INTO activity_participants (activity_id, user_id, status, updated_at)
SELECT a.activity_id, m.user_id,
       CASE WHEN m.user_id = a.created_by THEN 'going'
            WHEN (a.activity_id * 7 + m.user_id * 3) % 10 < 7 THEN 'going'
            WHEN (a.activity_id * 7 + m.user_id * 3) % 10 < 9 THEN 'maybe'
            ELSE 'not_going' END,
       a.created_at
FROM activities a
JOIN trip_members m ON m.trip_id = a.trip_id;

-- ---------------------------------------------------------------------------
-- 3) reservations: per trip an accommodation, an outbound and a return
--    transport booking, a ticket linked to a museum/tour activity and a
--    restaurant booking linked to a dinner. Created by the trip's organizer.
-- ---------------------------------------------------------------------------
WITH t AS (
    SELECT tr.trip_id, tr.start_date, tr.end_date, tr.base_currency,
           GREATEST(tr.end_date - tr.start_date, 1) AS nights,
           (SELECT MIN(user_id) FROM trip_members m
             WHERE m.trip_id = tr.trip_id AND m.member_role = 'organizer') AS organizer,
           (SELECT MIN(user_id) FROM trip_members m WHERE m.trip_id = tr.trip_id) AS any_member,
           COALESCE((SELECT city FROM trip_destinations d WHERE d.trip_id = tr.trip_id
                     ORDER BY stop_order LIMIT 1), 'City centre') AS city,
           COALESCE((SELECT rate_to_try FROM currencies WHERE currency_code = 'EUR'), 36.80)
             / (SELECT rate_to_try FROM currencies WHERE currency_code = tr.base_currency) AS eur_to_base
    FROM trips tr
    WHERE EXISTS (SELECT 1 FROM trip_members m WHERE m.trip_id = tr.trip_id)
),
rows AS (
    SELECT trip_id, NULL::INTEGER AS activity_id, COALESCE(organizer, any_member) AS created_by,
           'accommodation' AS rtype,
           (ARRAY['Hotel Centrale','City Boutique Hotel','Cave Suites','Riverside Apartments'])[trip_id % 4 + 1] AS provider,
           start_date + TIME '14:00' AS s, end_date + TIME '11:00' AS e,
           city || ' centre' AS address, ROUND(85 * nights * eur_to_base, 2) AS cost,
           base_currency AS cur, 'confirmed' AS status
    FROM t
    UNION ALL
    SELECT trip_id, NULL, COALESCE(organizer, any_member), 'flight',
           (ARRAY['Turkish Airlines','Pegasus','AJet'])[trip_id % 3 + 1],
           start_date + TIME '07:45', start_date + TIME '10:30',
           'Istanbul Airport (IST)', ROUND(140 * eur_to_base, 2), base_currency, 'confirmed'
    FROM t
    UNION ALL
    SELECT trip_id, NULL, COALESCE(organizer, any_member), 'transport',
           (ARRAY['Airport shuttle','Airport train','Private airport transfer'])[trip_id % 3 + 1],
           end_date + TIME '15:00', end_date + TIME '16:00',
           city || ' centre → airport', ROUND(30 * eur_to_base, 2), base_currency,
           CASE WHEN trip_id % 3 = 0 THEN 'pending' ELSE 'confirmed' END
    FROM t
    UNION ALL
    SELECT t.trip_id, a.activity_id, a.created_by, 'ticket', 'Official ticket office',
           a.activity_date + a.start_time, a.activity_date + a.end_time,
           a.location, ROUND(a.est_cost_per_person * (SELECT COUNT(*) FROM trip_members m WHERE m.trip_id = t.trip_id), 2),
           base_currency, CASE WHEN t.trip_id % 4 = 0 THEN 'cancelled' ELSE 'confirmed' END
    FROM t
    JOIN LATERAL (SELECT a.* FROM activities a JOIN activity_types ty USING (activity_type_id)
                  WHERE a.trip_id = t.trip_id AND a.start_time < '17:00'
                  ORDER BY (ty.name IN ('Museum','Tour')) DESC, a.activity_date, a.start_time LIMIT 1) a ON TRUE
    UNION ALL
    SELECT t.trip_id, a.activity_id, a.created_by, 'restaurant',
           (ARRAY['Trattoria da Mario','Old Town Kitchen','Sunset Terrace'])[t.trip_id % 3 + 1],
           a.activity_date + a.start_time, NULL, a.location, 0, base_currency, 'pending'
    FROM t
    JOIN LATERAL (SELECT a.* FROM activities a JOIN activity_types ty USING (activity_type_id)
                  WHERE a.trip_id = t.trip_id AND a.start_time >= '17:00'
                  ORDER BY (ty.name = 'Dinner') DESC, a.activity_date, a.start_time LIMIT 1) a ON TRUE
)
INSERT INTO reservations (trip_id, activity_id, created_by, reservation_type, provider,
                          confirmation_code, start_datetime, end_datetime, address,
                          cost, currency_code, status)
SELECT trip_id, activity_id, created_by, rtype, provider,
       CASE WHEN status = 'pending' THEN NULL
            ELSE UPPER(SUBSTR(MD5(trip_id || rtype || provider), 1, 8)) END,
       s, e, address, cost, cur, status
FROM rows
WHERE created_by IS NOT NULL
ORDER BY trip_id, s;

-- ---------------------------------------------------------------------------
-- 4) Timestamps. The sample data describes 2 December 2026, 12:00, the same
--    moment as the data of 01 and 02, so nothing may be recorded later. The rows
--    above got CURRENT_TIMESTAMP (the start of this transaction); they are moved
--    to a realistic moment after the creator joined the trip and before 12:00.
-- ---------------------------------------------------------------------------
UPDATE activities a
SET created_at = GREATEST(m.joined_at::TIMESTAMP,
                          LEAST(m.joined_at::TIMESTAMP + make_interval(hours => 2 + a.activity_id % 48),
                                TIMESTAMP '2026-12-02 11:00' - make_interval(mins => a.activity_id * 7 % 600)))
FROM trip_members m
WHERE m.trip_id = a.trip_id AND m.user_id = a.created_by
  AND a.created_at = CURRENT_TIMESTAMP;

-- An answer is given after both the activity exists and the member joined.
UPDATE activity_participants p
SET updated_at = GREATEST(a.created_at, m.joined_at::TIMESTAMP,
                          LEAST(GREATEST(a.created_at, m.joined_at::TIMESTAMP)
                                + make_interval(hours => 1 + (p.user_id * 7 + p.activity_id) % 36),
                                TIMESTAMP '2026-12-02 11:59' - make_interval(mins => (p.user_id * 13 + p.activity_id * 5) % 50)))
FROM activities a, trip_members m
WHERE a.activity_id = p.activity_id
  AND m.trip_id = a.trip_id AND m.user_id = p.user_id
  AND p.updated_at = CURRENT_TIMESTAMP;

UPDATE reservations r
SET created_at = GREATEST(m.joined_at::TIMESTAMP,
                          LEAST(m.joined_at::TIMESTAMP + make_interval(hours => 3 + r.reservation_id % 40),
                                TIMESTAMP '2026-12-02 11:30' - make_interval(mins => r.reservation_id * 11 % 600)))
FROM trip_members m
WHERE m.trip_id = r.trip_id AND m.user_id = r.created_by
  AND r.created_at = CURRENT_TIMESTAMP;
UPDATE reservations SET updated_at = created_at WHERE updated_at = CURRENT_TIMESTAMP;

COMMIT;

-- Summary
SELECT 'activities' AS table_name, COUNT(*) AS row_count FROM activities
UNION ALL SELECT 'activity_participants', COUNT(*) FROM activity_participants
UNION ALL SELECT 'reservations', COUNT(*) FROM reservations;
