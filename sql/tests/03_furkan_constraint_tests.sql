-- Team Dynamix - BBF 302E
-- Owner: Furkan Özkan
-- Constraint validation tests for: activities, activity_participants, reservations
--
-- Run after the schema and the sample data (01 - 05):
--   psql -U postgres -d team_dynamix -f sql/tests/03_furkan_constraint_tests.sql
-- Every test runs inside one transaction that is rolled back at the end, so no
-- test data is left behind. Each line prints PASS or FAIL with the error the
-- database raised (SQLSTATE), e.g. 23514 check_violation.

\set ON_ERROR_STOP on
\pset footer off

BEGIN;

-- expect(test name, statement, expected SQLSTATE): runs the statement in a
-- sub-transaction and reports whether the database refused it with that error.
CREATE FUNCTION pg_temp.expect(test TEXT, stmt TEXT, expected TEXT)
RETURNS TEXT LANGUAGE plpgsql AS $$
BEGIN
    EXECUTE stmt;
    RETURN 'FAIL  ' || test || '  (statement was accepted)';
EXCEPTION WHEN OTHERS THEN
    IF SQLSTATE = expected THEN
        RETURN 'PASS  ' || test || '  (' || SQLSTATE || ' ' || SQLERRM || ')';
    END IF;
    RETURN 'FAIL  ' || test || '  (got ' || SQLSTATE || ' ' || SQLERRM || ')';
END $$;

-- Own test trip (demo user 3 and a fresh user u) with one activity, two
-- participations, a reservation linked to the activity and an expense made
-- from the reservation.
SELECT activity_type_id AS atype FROM activity_types ORDER BY activity_type_id LIMIT 1 \gset
SELECT category_id AS cat FROM expense_categories ORDER BY category_id LIMIT 1 \gset
INSERT INTO users (full_name, email, password_hash)
VALUES ('Activity Test User', 'activity.test@example.com', 'x')
RETURNING user_id AS u \gset
INSERT INTO trips (name, start_date, end_date, base_currency, created_by)
VALUES ('Activities test trip', DATE '2027-09-01', DATE '2027-09-05', 'TRY', 3)
RETURNING trip_id AS t \gset
INSERT INTO trip_members (trip_id, user_id, member_role)
VALUES (:t, 3, 'organizer'), (:t, :u, 'member');
INSERT INTO activities (trip_id, activity_type_id, created_by, title, activity_date,
                        start_time, end_time, est_cost_per_person)
VALUES (:t, :atype, :u, 'Museum visit', DATE '2027-09-02', TIME '10:00', TIME '12:00', 250.00)
RETURNING activity_id AS act \gset
INSERT INTO activity_participants (activity_id, user_id, status)
VALUES (:act, 3, 'going'), (:act, :u, 'maybe');
INSERT INTO reservations (trip_id, activity_id, created_by, reservation_type, provider,
                          start_datetime, end_datetime, cost, currency_code, status)
VALUES (:t, :act, 3, 'ticket', 'Museum ticket office', TIMESTAMP '2027-09-02 10:00',
        TIMESTAMP '2027-09-02 12:00', 500.00, 'TRY', 'confirmed')
RETURNING reservation_id AS res \gset
INSERT INTO expenses (trip_id, category_id, paid_by, created_by, activity_id, reservation_id,
                      description, amount, currency_code, exchange_rate, expense_date, split_method)
VALUES (:t, :cat, 3, 3, :act, :res, 'Ticket: Museum ticket office', 500.00, 'TRY', 1,
        DATE '2027-09-02', 'equal')
RETURNING expense_id AS exp \gset

\set acols 'INSERT INTO activities (trip_id, activity_type_id, created_by, title, activity_date, start_time, end_time, est_cost_per_person) VALUES '
\set rcols 'INSERT INTO reservations (trip_id, created_by, reservation_type, provider, start_datetime, end_datetime, cost, currency_code, status) VALUES '

SELECT r AS result FROM (VALUES
-- foreign keys (23503)
 (pg_temp.expect('FK activities.trip_id: unknown trip',
   format(:'acols' || '(999999, %s, 3, %L, DATE %L, NULL, NULL, NULL)',
          :atype, 'Walk', '2027-09-02'), '23503')),
 (pg_temp.expect('FK activities.activity_type_id: unknown type',
   format(:'acols' || '(%s, 999999, 3, %L, DATE %L, NULL, NULL, NULL)',
          :t, 'Walk', '2027-09-02'), '23503')),
 (pg_temp.expect('FK activities.created_by: unknown user',
   format(:'acols' || '(%s, %s, 999999, %L, DATE %L, NULL, NULL, NULL)',
          :t, :atype, 'Walk', '2027-09-02'), '23503')),
 (pg_temp.expect('FK activity_participants.activity_id: unknown activity',
   'INSERT INTO activity_participants (activity_id, user_id, status) VALUES (999999, 3, ''going'')', '23503')),
 (pg_temp.expect('FK activity_participants.user_id: unknown user',
   format('INSERT INTO activity_participants (activity_id, user_id, status) VALUES (%s, 999999, %L)',
          :act, 'going'), '23503')),
 (pg_temp.expect('FK reservations.trip_id: unknown trip',
   format(:'rcols' || '(999999, 3, %L, %L, TIMESTAMP %L, NULL, 100, %L, %L)',
          'ticket', 'Box office', '2027-09-02 10:00', 'TRY', 'pending'), '23503')),
 (pg_temp.expect('FK reservations.activity_id: unknown activity',
   format('INSERT INTO reservations (trip_id, activity_id, created_by, reservation_type, provider, start_datetime, cost, currency_code) VALUES (%s, 999999, 3, %L, %L, TIMESTAMP %L, 100, %L)',
          :t, 'ticket', 'Box office', '2027-09-02 10:00', 'TRY'), '23503')),
 (pg_temp.expect('FK reservations (trip_id, activity_id): the activity of another trip cannot be linked',
   format('INSERT INTO reservations (trip_id, activity_id, created_by, reservation_type, provider, start_datetime, cost, currency_code) VALUES (%s, %s, 3, %L, %L, TIMESTAMP %L, 100, %L)',
          :t, (SELECT MIN(activity_id) FROM activities WHERE trip_id <> :t), 'ticket', 'Box office', '2027-09-02 10:00', 'TRY'), '23503')),
 (pg_temp.expect('FK reservations.created_by: unknown user',
   format(:'rcols' || '(%s, 999999, %L, %L, TIMESTAMP %L, NULL, 100, %L, %L)',
          :t, 'ticket', 'Box office', '2027-09-02 10:00', 'TRY', 'pending'), '23503')),
 (pg_temp.expect('FK reservations.currency_code: unknown currency',
   format(:'rcols' || '(%s, 3, %L, %L, TIMESTAMP %L, NULL, 100, %L, %L)',
          :t, 'ticket', 'Box office', '2027-09-02 10:00', 'XYZ', 'pending'), '23503')),
 (pg_temp.expect('NO ACTION: a used activity type cannot be deleted',
   format('DELETE FROM activity_types WHERE activity_type_id = %s', :atype), '23503')),
 (pg_temp.expect('NO ACTION: a user with participations cannot be deleted',
   format('DELETE FROM users WHERE user_id = %s', :u), '23503')),
-- composite PK and UNIQUE (23505)
 (pg_temp.expect('PK activity_participants (activity_id, user_id): one answer per member',
   format('INSERT INTO activity_participants (activity_id, user_id, status) VALUES (%s, 3, %L)',
          :act, 'maybe'), '23505')),
 (pg_temp.expect('UNIQUE expenses.reservation_id: a reservation becomes an expense only once (FR-15)',
   format('INSERT INTO expenses (trip_id, category_id, paid_by, created_by, reservation_id, description, amount, currency_code, exchange_rate, expense_date, split_method) VALUES (%s, %s, 3, 3, %s, %L, 500, %L, 1, DATE %L, %L)',
          :t, :cat, :res, 'Second conversion', 'TRY', '2027-09-02', 'equal'), '23505')),
-- CHECK constraints (23514)
 (pg_temp.expect('CHECK activities: end_time > start_time (end before start)',
   format(:'acols' || '(%s, %s, 3, %L, DATE %L, TIME %L, TIME %L, NULL)',
          :t, :atype, 'Walk', '2027-09-02', '14:00', '13:00'), '23514')),
 (pg_temp.expect('CHECK activities: end_time > start_time (same time refused)',
   format('UPDATE activities SET end_time = start_time WHERE activity_id = %s', :act), '23514')),
 (pg_temp.expect('CHECK activities.est_cost_per_person >= 0',
   format('UPDATE activities SET est_cost_per_person = -1 WHERE activity_id = %s', :act), '23514')),
 (pg_temp.expect('CHECK activity_participants.status in (going, maybe, not_going)',
   format('UPDATE activity_participants SET status = %L WHERE activity_id = %s AND user_id = 3',
          'attending', :act), '23514')),
 (pg_temp.expect('CHECK reservations.reservation_type in the allowed list',
   format(:'rcols' || '(%s, 3, %L, %L, TIMESTAMP %L, NULL, 100, %L, %L)',
          :t, 'cruise', 'Box office', '2027-09-02 10:00', 'TRY', 'pending'), '23514')),
 (pg_temp.expect('CHECK reservations.status in (pending, confirmed, cancelled)',
   format('UPDATE reservations SET status = %L WHERE reservation_id = %s', 'booked', :res), '23514')),
 (pg_temp.expect('CHECK reservations.cost >= 0',
   format('UPDATE reservations SET cost = -10 WHERE reservation_id = %s', :res), '23514')),
 (pg_temp.expect('CHECK reservations: end_datetime >= start_datetime',
   format(:'rcols' || '(%s, 3, %L, %L, TIMESTAMP %L, TIMESTAMP %L, 100, %L, %L)',
          :t, 'accommodation', 'Hotel', '2027-09-03 14:00', '2027-09-02 11:00', 'TRY', 'pending'), '23514')),
-- data types (22003 numeric_value_out_of_range, 22001 string_data_right_truncation)
 (pg_temp.expect('NUMERIC(12,2): reservation cost too large',
   format('UPDATE reservations SET cost = 10000000000 WHERE reservation_id = %s', :res), '22003')),
 (pg_temp.expect('VARCHAR(150): activity title too long',
   format(:'acols' || '(%s, %s, 3, %L, DATE %L, NULL, NULL, NULL)',
          :t, :atype, repeat('x', 151), '2027-09-02'), '22001')),
 (pg_temp.expect('VARCHAR(100): reservation provider too long',
   format(:'rcols' || '(%s, 3, %L, %L, TIMESTAMP %L, NULL, 100, %L, %L)',
          :t, 'ticket', repeat('x', 101), '2027-09-02 10:00', 'TRY', 'pending'), '22001')),
-- NOT NULL (23502)
 (pg_temp.expect('NOT NULL activities.title',
   format(:'acols' || '(%s, %s, 3, NULL, DATE %L, NULL, NULL, NULL)',
          :t, :atype, '2027-09-02'), '23502')),
 (pg_temp.expect('NOT NULL activities.activity_date',
   format(:'acols' || '(%s, %s, 3, %L, NULL, NULL, NULL, NULL)',
          :t, :atype, 'Walk'), '23502')),
 (pg_temp.expect('NOT NULL activity_participants.status',
   format('UPDATE activity_participants SET status = NULL WHERE activity_id = %s AND user_id = 3', :act), '23502')),
 (pg_temp.expect('NOT NULL reservations.provider',
   format(:'rcols' || '(%s, 3, %L, NULL, TIMESTAMP %L, NULL, 100, %L, %L)',
          :t, 'ticket', '2027-09-02 10:00', 'TRY', 'pending'), '23502')),
 (pg_temp.expect('NOT NULL reservations.start_datetime',
   format(:'rcols' || '(%s, 3, %L, %L, NULL, NULL, 100, %L, %L)',
          :t, 'ticket', 'Box office', 'TRY', 'pending'), '23502')),
-- IDENTITY (428C9 generated_always)
 (pg_temp.expect('GENERATED ALWAYS: activity_id cannot be set by hand',
   format('INSERT INTO activities (activity_id, trip_id, activity_type_id, created_by, title, activity_date) VALUES (1, %s, %s, 3, %L, DATE %L)',
          :t, :atype, 'Walk', '2027-09-02'), '428C9')),
 (pg_temp.expect('GENERATED ALWAYS: reservation_id cannot be set by hand',
   format('INSERT INTO reservations (reservation_id, trip_id, created_by, reservation_type, provider, start_datetime, cost, currency_code) VALUES (1, %s, 3, %L, %L, TIMESTAMP %L, 100, %L)',
          :t, 'ticket', 'Box office', '2027-09-02 10:00', 'TRY'), '428C9'))
) AS v(r);

-- Values the constraints must accept: no times at all, a free activity,
-- a zero-cost reservation and an end equal to the start.
INSERT INTO activities (trip_id, activity_type_id, created_by, title, activity_date,
                        est_cost_per_person)
VALUES (:t, :atype, 3, 'Free walk, time open', DATE '2027-09-03', 0.00);
INSERT INTO reservations (trip_id, created_by, reservation_type, provider, start_datetime,
                          end_datetime, cost, currency_code)
VALUES (:t, 3, 'restaurant', 'Free table booking', TIMESTAMP '2027-09-03 19:00',
        TIMESTAMP '2027-09-03 19:00', 0.00, 'TRY');
SELECT 'PASS  NULL times, cost 0.00 and end = start are accepted' AS result;

-- Upsert used by the participation buttons (FR-12): the second answer updates the row.
INSERT INTO activity_participants (activity_id, user_id, status)
VALUES (:act, :u, 'going')
ON CONFLICT (activity_id, user_id) DO UPDATE SET status = EXCLUDED.status;
SELECT CASE WHEN status = 'going' THEN 'PASS' ELSE 'FAIL' END
       || '  ON CONFLICT upsert changed maybe to going (one row kept)' AS result
FROM activity_participants WHERE activity_id = :act AND user_id = :u;

-- ON DELETE CASCADE on activity_participants and SET NULL on reservations and
-- expenses: deleting the activity removes the answers and keeps the rest (FR-11).
DELETE FROM activities WHERE activity_id = :act;
SELECT CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END
       || '  CASCADE removed the participations of a deleted activity' AS result
FROM activity_participants WHERE activity_id = :act;
SELECT CASE WHEN COUNT(*) = 1 AND MIN(activity_id) IS NULL THEN 'PASS' ELSE 'FAIL' END
       || '  SET NULL (activity_id): reservation kept in its trip, activity link cleared' AS result
FROM reservations WHERE reservation_id = :res AND trip_id = :t;
SELECT CASE WHEN COUNT(*) = 1 AND MIN(activity_id) IS NULL THEN 'PASS' ELSE 'FAIL' END
       || '  SET NULL: expense kept, activity link cleared' AS result
FROM expenses WHERE expense_id = :exp;

-- ON DELETE CASCADE from trips: a trip without money records takes its
-- activities, participations and reservations with it (FR-07).
DELETE FROM expenses WHERE expense_id = :exp;
DELETE FROM trips WHERE trip_id = :t;
SELECT CASE WHEN (SELECT COUNT(*) FROM activities WHERE trip_id = :t) = 0
             AND (SELECT COUNT(*) FROM reservations WHERE trip_id = :t) = 0
            THEN 'PASS' ELSE 'FAIL' END
       || '  CASCADE removed the activities and reservations of a deleted trip' AS result;

-- Consistency of the sample data: every activity lies inside its trip dates.
SELECT CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END
       || '  every activity date is within its trip dates (' || COUNT(*) || ' rows off)' AS result
FROM activities a
JOIN trips t ON t.trip_id = a.trip_id
WHERE a.activity_date NOT BETWEEN t.start_date AND t.end_date;

-- Consistency of the sample data: every participant is a member of that trip.
SELECT CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END
       || '  every participant is a member of the trip (' || COUNT(*) || ' rows off)' AS result
FROM activity_participants p
JOIN activities a ON a.activity_id = p.activity_id
WHERE NOT EXISTS (SELECT 1 FROM trip_members m
                  WHERE m.trip_id = a.trip_id AND m.user_id = p.user_id);

-- Consistency of the sample data: a linked activity belongs to the same trip.
SELECT CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END
       || '  every linked activity is in the reservation''s trip (' || COUNT(*) || ' rows off)' AS result
FROM reservations r
JOIN activities a ON a.activity_id = r.activity_id
WHERE a.trip_id <> r.trip_id;

-- Consistency of the sample data: creators are members of the trip.
SELECT CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END
       || '  every activity and reservation creator is a trip member (' || COUNT(*) || ' rows off)' AS result
FROM (SELECT trip_id, created_by FROM activities
      UNION ALL SELECT trip_id, created_by FROM reservations) x
WHERE NOT EXISTS (SELECT 1 FROM trip_members m
                  WHERE m.trip_id = x.trip_id AND m.user_id = x.created_by);

-- NFR-06: the columns of every foreign key are the leading columns of an
-- index, in any order (sql/schema/06_furkan_indexes.sql), so CASCADE /
-- SET NULL and the lookups "rows of this trip / of this user" do not read
-- whole tables.
SELECT CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END
       || '  every foreign key is indexed (' || COUNT(*) || ' without an index'
       || COALESCE(': ' || string_agg(c.conrelid::regclass || '.' || c.conname, ', '), '') || ')' AS result
FROM pg_constraint c
WHERE c.contype = 'f'
  AND NOT EXISTS (SELECT 1 FROM pg_index i
                  WHERE i.indrelid = c.conrelid
                    AND (SELECT array_agg(k ORDER BY k)
                         FROM unnest((i.indkey::INT2[])[0:cardinality(c.conkey) - 1]) k)
                      = (SELECT array_agg(k ORDER BY k) FROM unnest(c.conkey) k));

ROLLBACK;
\echo 'Tests finished - all test data rolled back.'
