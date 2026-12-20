-- Team Dynamix - BBF 302E
-- Owner: Burak Ceylan
-- Constraint validation tests for: trips, trip_destinations, trip_members, trip_invitations
--
-- Run after the schema and the sample data (01, 02, 04 and 05 for the RESTRICT test):
--   psql -U postgres -d team_dynamix -f sql/tests/02_burak_constraint_tests.sql
-- Every test runs inside one transaction that is rolled back at the end, so no
-- test data is left behind. Each line prints PASS or FAIL with the error the
-- database raised (SQLSTATE), e.g. 23503 foreign_key_violation.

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

-- A trip of our own to test against (the demo user, ID 3, as organizer).
INSERT INTO trips (name, start_date, end_date, base_currency, created_by)
VALUES ('Constraint test trip', DATE '2027-09-01', DATE '2027-09-05', 'TRY', 3)
RETURNING trip_id AS t \gset
INSERT INTO trip_members (trip_id, user_id, member_role) VALUES (:t, 3, 'organizer');
INSERT INTO trip_destinations (trip_id, city, country, timezone, arrival_date, departure_date, stop_order)
VALUES (:t, 'Istanbul', 'Türkiye', 'Europe/Istanbul', DATE '2027-09-01', DATE '2027-09-03', 1);
INSERT INTO trip_invitations (trip_id, invited_user_id, invited_by) VALUES (:t, 4, 3);
SELECT MIN(trip_id) AS money_trip FROM expenses \gset

SELECT r AS result FROM (VALUES
-- foreign keys (23503)
 (pg_temp.expect('FK trips.created_by: unknown user',
   format('INSERT INTO trips (name, start_date, end_date, base_currency, created_by) VALUES (%L, %L, %L, %L, %s)',
          'x', '2027-01-01', '2027-01-02', 'TRY', 999999), '23503')),
 (pg_temp.expect('FK trips.base_currency: unknown currency',
   format('INSERT INTO trips (name, start_date, end_date, base_currency, created_by) VALUES (%L, %L, %L, %L, %s)',
          'x', '2027-01-01', '2027-01-02', 'XYZ', 3), '23503')),
 (pg_temp.expect('FK trip_members.trip_id: unknown trip',
   'INSERT INTO trip_members (trip_id, user_id) VALUES (999999, 3)', '23503')),
 (pg_temp.expect('FK trip_invitations.invited_user_id: unknown user',
   format('INSERT INTO trip_invitations (trip_id, invited_user_id, invited_by) VALUES (%s, 999999, 3)', :t), '23503')),
 (pg_temp.expect('RESTRICT: a trip with expenses cannot be deleted',
   format('DELETE FROM trips WHERE trip_id = %s', :money_trip), '23503')),
-- CHECK constraints (23514)
 (pg_temp.expect('CHECK end_date >= start_date',
   format('UPDATE trips SET end_date = %L WHERE trip_id = %s', '2027-08-01', :t), '23514')),
 (pg_temp.expect('CHECK archived trip needs archived_at',
   format('UPDATE trips SET status = %L WHERE trip_id = %s', 'archived', :t), '23514')),
 (pg_temp.expect('CHECK status in (active, archived)',
   format('UPDATE trips SET status = %L, archived_at = now() WHERE trip_id = %s', 'deleted', :t), '23514')),
 (pg_temp.expect('CHECK stop_order > 0',
   format('INSERT INTO trip_destinations (trip_id, city, country, timezone, arrival_date, departure_date, stop_order) VALUES (%s, %L, %L, %L, %L, %L, 0)',
          :t, 'Bursa', 'Türkiye', 'Europe/Istanbul', '2027-09-03', '2027-09-04'), '23514')),
 (pg_temp.expect('CHECK departure_date >= arrival_date',
   format('INSERT INTO trip_destinations (trip_id, city, country, timezone, arrival_date, departure_date, stop_order) VALUES (%s, %L, %L, %L, %L, %L, 2)',
          :t, 'Bursa', 'Türkiye', 'Europe/Istanbul', '2027-09-04', '2027-09-03'), '23514')),
 (pg_temp.expect('CHECK time zone must be a valid IANA name (GMT+3 refused)',
   format('INSERT INTO trip_destinations (trip_id, city, country, timezone, arrival_date, departure_date, stop_order) VALUES (%s, %L, %L, %L, %L, %L, 2)',
          :t, 'Bursa', 'Türkiye', 'GMT+3', '2027-09-03', '2027-09-04'), '23514')),
 (pg_temp.expect('CHECK time zone must not be an offset (Etc/GMT+3 refused)',
   format('INSERT INTO trip_destinations (trip_id, city, country, timezone, arrival_date, departure_date, stop_order) VALUES (%s, %L, %L, %L, %L, %L, 2)',
          :t, 'Bursa', 'Türkiye', 'Etc/GMT+3', '2027-09-03', '2027-09-04'), '23514')),
 (pg_temp.expect('CHECK time zone must exist (Mars/Olympus refused)',
   format('INSERT INTO trip_destinations (trip_id, city, country, timezone, arrival_date, departure_date, stop_order) VALUES (%s, %L, %L, %L, %L, %L, 2)',
          :t, 'Bursa', 'Türkiye', 'Mars/Olympus', '2027-09-03', '2027-09-04'), '23514')),
 (pg_temp.expect('CHECK member_role in (organizer, member)',
   format('UPDATE trip_members SET member_role = %L WHERE trip_id = %s', 'owner', :t), '23514')),
 (pg_temp.expect('CHECK nobody invites themselves',
   format('INSERT INTO trip_invitations (trip_id, invited_user_id, invited_by) VALUES (%s, 3, 3)', :t), '23514')),
 (pg_temp.expect('CHECK invitation answered after it was sent',
   format('UPDATE trip_invitations SET status = %L, responded_at = sent_at - interval %L WHERE trip_id = %s',
          'declined', '1 day', :t), '23514')),
-- UNIQUE / PRIMARY KEY (23505)
 (pg_temp.expect('UNIQUE (trip_id, stop_order)',
   format('INSERT INTO trip_destinations (trip_id, city, country, timezone, arrival_date, departure_date, stop_order) VALUES (%s, %L, %L, %L, %L, %L, 1)',
          :t, 'Bursa', 'Türkiye', 'Europe/Istanbul', '2027-09-03', '2027-09-04'), '23505')),
 (pg_temp.expect('PK (trip_id, user_id): no double membership',
   format('INSERT INTO trip_members (trip_id, user_id) VALUES (%s, 3)', :t), '23505')),
 (pg_temp.expect('Partial UNIQUE: one pending invitation per user and trip',
   format('INSERT INTO trip_invitations (trip_id, invited_user_id, invited_by) VALUES (%s, 4, 3)', :t), '23505')),
-- NOT NULL (23502)
 (pg_temp.expect('NOT NULL trips.name',
   format('INSERT INTO trips (name, start_date, end_date, base_currency, created_by) VALUES (NULL, %L, %L, %L, 3)',
          '2027-01-01', '2027-01-02', 'TRY'), '23502')),
 (pg_temp.expect('NOT NULL trip_destinations.timezone',
   format('INSERT INTO trip_destinations (trip_id, city, country, timezone, arrival_date, departure_date, stop_order) VALUES (%s, %L, %L, NULL, %L, %L, 2)',
          :t, 'Bursa', 'Türkiye', '2027-09-03', '2027-09-04'), '23502'))
) AS v(r);

-- Allowed again after an answer: the partial index covers only pending rows.
UPDATE trip_invitations SET status = 'declined', responded_at = CURRENT_TIMESTAMP WHERE trip_id = :t;
INSERT INTO trip_invitations (trip_id, invited_user_id, invited_by) VALUES (:t, 4, 3);
SELECT CASE WHEN COUNT(*) = 2 THEN 'PASS' ELSE 'FAIL' END
       || '  a declined user can be invited again (partial index)' AS result
FROM trip_invitations WHERE trip_id = :t AND invited_user_id = 4;

-- trip_timezone() follows the stops' dates, not their order on the route:
-- Tokyo (4-5 Sep) is visited after Istanbul (1-3 Sep) but put first on the route.
INSERT INTO trip_destinations (trip_id, city, country, timezone, arrival_date, departure_date, stop_order)
VALUES (:t, 'Tokyo', 'Japan', 'Asia/Tokyo', DATE '2027-09-04', DATE '2027-09-05', 2);
UPDATE trip_destinations SET stop_order = stop_order + 1000 WHERE trip_id = :t;
UPDATE trip_destinations SET stop_order = CASE WHEN city = 'Tokyo' THEN 1 ELSE 2 END WHERE trip_id = :t;
SELECT CASE WHEN trip_timezone(:t, DATE '2027-08-20') = 'Europe/Istanbul'   -- before the trip
             AND trip_timezone(:t, DATE '2027-09-02') = 'Europe/Istanbul'   -- during the first stop
             AND trip_timezone(:t, DATE '2027-09-20') = 'Asia/Tokyo'        -- after the trip
            THEN 'PASS' ELSE 'FAIL' END
       || '  trip_timezone() picks the stop by its dates, not by its place on the route' AS result;

-- ON DELETE CASCADE: deleting the test trip removes its stops, members and invitations.
DELETE FROM trips WHERE trip_id = :t;
SELECT CASE WHEN (SELECT COUNT(*) FROM trip_destinations WHERE trip_id = :t)
               + (SELECT COUNT(*) FROM trip_members WHERE trip_id = :t)
               + (SELECT COUNT(*) FROM trip_invitations WHERE trip_id = :t) = 0
            THEN 'PASS' ELSE 'FAIL' END
       || '  CASCADE removed the stops, members and invitations of a deleted trip' AS result;

ROLLBACK;
\echo 'Tests finished - all test data rolled back.'
