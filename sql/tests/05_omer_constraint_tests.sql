-- Team Dynamix - BBF 302E
-- Owner: Ömer Faruk Güveloğlu
-- Constraint validation tests for: payments, notifications
--
-- Run after the schema and the sample data (01 - 05):
--   psql -U postgres -d team_dynamix -f sql/tests/05_omer_constraint_tests.sql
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

-- A trip of our own (demo user 3 and user 4) with one payment and one notification.
INSERT INTO trips (name, start_date, end_date, base_currency, created_by)
VALUES ('Payments test trip', DATE '2027-09-01', DATE '2027-09-05', 'TRY', 3)
RETURNING trip_id AS t \gset
INSERT INTO trip_members (trip_id, user_id, member_role) VALUES (:t, 3, 'organizer'), (:t, 4, 'member');
INSERT INTO payments (trip_id, payer_id, receiver_id, amount, currency_code, exchange_rate,
                      payment_date, method)
VALUES (:t, 4, 3, 100.00, 'TRY', 1, CURRENT_DATE, 'cash')
RETURNING payment_id AS p, status AS default_status \gset
INSERT INTO notifications (user_id, trip_id, notif_type, message)
VALUES (3, :t, 'payment_to_confirm', 'Test notification')
RETURNING notification_id AS n, is_read AS default_is_read \gset

-- A user whose only record is one payment, so that only the payments foreign key
-- can refuse deleting them (the NO ACTION test below).
INSERT INTO users (full_name, email, password_hash)
VALUES ('Payer Only', 'payer.only@teamdynamix.test', 'x')
RETURNING user_id AS lone \gset
INSERT INTO payments (trip_id, payer_id, receiver_id, amount, currency_code, exchange_rate,
                      payment_date, method)
VALUES (:t, :lone, 3, 5.00, 'TRY', 1, CURRENT_DATE, 'cash');

-- payments(trip_id, payer_id, receiver_id, amount, currency_code, exchange_rate, payment_date, method)
\set cols 'INSERT INTO payments (trip_id, payer_id, receiver_id, amount, currency_code, exchange_rate, payment_date, method) VALUES '

SELECT r AS result FROM (VALUES
-- foreign keys (23503)
 (pg_temp.expect('FK payments.trip_id: unknown trip',
   format(:'cols' || '(999999, 4, 3, 10, %L, 1, CURRENT_DATE, %L)', 'TRY', 'cash'), '23503')),
 (pg_temp.expect('FK payments.payer_id: unknown user',
   format(:'cols' || '(%s, 999999, 3, 10, %L, 1, CURRENT_DATE, %L)', :t, 'TRY', 'cash'), '23503')),
 (pg_temp.expect('FK payments.receiver_id: unknown user',
   format(:'cols' || '(%s, 4, 999999, 10, %L, 1, CURRENT_DATE, %L)', :t, 'TRY', 'cash'), '23503')),
 (pg_temp.expect('FK payments.currency_code: unknown currency',
   format(:'cols' || '(%s, 4, 3, 10, %L, 1, CURRENT_DATE, %L)', :t, 'XYZ', 'cash'), '23503')),
 (pg_temp.expect('FK notifications.user_id: unknown user',
   format('INSERT INTO notifications (user_id, notif_type, message) VALUES (999999, %L, %L)',
          'invitation', 'x'), '23503')),
 (pg_temp.expect('RESTRICT: a trip with payments cannot be deleted',
   format('DELETE FROM trips WHERE trip_id = %s', :t), '23503')),
 (pg_temp.expect('NO ACTION: a user with payments cannot be deleted',
   format('DELETE FROM users WHERE user_id = %s', :lone), '23503')),
-- CHECK constraints (23514)
 (pg_temp.expect('CHECK amount > 0 (zero refused)',
   format(:'cols' || '(%s, 4, 3, 0, %L, 1, CURRENT_DATE, %L)', :t, 'TRY', 'cash'), '23514')),
 (pg_temp.expect('CHECK amount > 0 (negative refused)',
   format('UPDATE payments SET amount = -5 WHERE payment_id = %s', :p), '23514')),
 (pg_temp.expect('CHECK exchange_rate > 0',
   format(:'cols' || '(%s, 4, 3, 10, %L, 0, CURRENT_DATE, %L)', :t, 'TRY', 'cash'), '23514')),
 (pg_temp.expect('CHECK receiver_id <> payer_id (nobody pays themselves)',
   format(:'cols' || '(%s, 4, 4, 10, %L, 1, CURRENT_DATE, %L)', :t, 'TRY', 'cash'), '23514')),
 (pg_temp.expect('CHECK method in (cash, bank_transfer, card, other)',
   format(:'cols' || '(%s, 4, 3, 10, %L, 1, CURRENT_DATE, %L)', :t, 'TRY', 'crypto'), '23514')),
 (pg_temp.expect('CHECK status in (pending, confirmed, rejected)',
   format('UPDATE payments SET status = %L WHERE payment_id = %s', 'done', :p), '23514')),
 (pg_temp.expect('CHECK notif_type is one of the 7 known types',
   format('INSERT INTO notifications (user_id, notif_type, message) VALUES (3, %L, %L)',
          'hello', 'x'), '23514')),
-- data types (22003 numeric_value_out_of_range, 22001 string_data_right_truncation)
 (pg_temp.expect('NUMERIC(12,2): amount too large',
   format(:'cols' || '(%s, 4, 3, 10000000000, %L, 1, CURRENT_DATE, %L)', :t, 'TRY', 'cash'), '22003')),
 (pg_temp.expect('VARCHAR(255): message too long',
   format('INSERT INTO notifications (user_id, notif_type, message) VALUES (3, %L, %L)',
          'invitation', repeat('x', 256)), '22001')),
-- NOT NULL (23502)
 (pg_temp.expect('NOT NULL payments.amount',
   format(:'cols' || '(%s, 4, 3, NULL, %L, 1, CURRENT_DATE, %L)', :t, 'TRY', 'cash'), '23502')),
 (pg_temp.expect('NOT NULL payments.payment_date',
   format(:'cols' || '(%s, 4, 3, 10, %L, 1, NULL, %L)', :t, 'TRY', 'cash'), '23502')),
 (pg_temp.expect('NOT NULL notifications.message',
   format('INSERT INTO notifications (user_id, notif_type, message) VALUES (3, %L, NULL)',
          'invitation'), '23502')),
-- IDENTITY (428C9 generated_always): ids are given by the database only
 (pg_temp.expect('GENERATED ALWAYS: payment_id cannot be set by hand',
   format('INSERT INTO payments (payment_id, trip_id, payer_id, receiver_id, amount, currency_code, exchange_rate, payment_date, method) VALUES (1, %s, 4, 3, 10, %L, 1, CURRENT_DATE, %L)',
          :t, 'TRY', 'cash'), '428C9'))
) AS v(r);

-- Defaults: a new payment is pending, a new notification is unread.
SELECT CASE WHEN :'default_status' = 'pending' AND :'default_is_read' = 'f'
            THEN 'PASS' ELSE 'FAIL' END
       || '  defaults: payments.status = pending, notifications.is_read = FALSE' AS result;

-- A notification without a trip is allowed (trip_id may be NULL).
INSERT INTO notifications (user_id, trip_id, notif_type, message)
VALUES (3, NULL, 'invitation', 'No trip');
SELECT 'PASS  notifications.trip_id may be NULL' AS result;

-- ON DELETE CASCADE on notifications.user_id: a user without trip data can be
-- deleted, and the notifications go with them.
INSERT INTO users (full_name, email, password_hash)
VALUES ('Cascade Test', 'cascade.test@example.com', 'x')
RETURNING user_id AS u \gset
INSERT INTO notifications (user_id, notif_type, message)
VALUES (:u, 'invitation', 'one'), (:u, 'invitation', 'two');
DELETE FROM users WHERE user_id = :u;
SELECT CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END
       || '  CASCADE removed the notifications of a deleted user' AS result
FROM notifications WHERE user_id = :u;

-- ON DELETE CASCADE on notifications.trip_id: once the payments are gone, the
-- trip can be deleted and its notifications go with it.
DELETE FROM payments WHERE trip_id = :t;
DELETE FROM trips WHERE trip_id = :t;
SELECT CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END
       || '  CASCADE removed the notifications of a deleted trip' AS result
FROM notifications WHERE trip_id = :t;

-- Consistency of the sample data: in every trip the member balances add up to 0
-- (only confirmed payments count, every amount in the trip's base currency).
SELECT CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END
       || '  balances add up to 0 in every trip (' || COUNT(*) || ' trips off)' AS result
FROM (
    SELECT m.trip_id
    FROM trip_members m
    CROSS JOIN LATERAL (
        SELECT COALESCE((SELECT SUM(e.amount * e.exchange_rate) FROM expenses e
                         WHERE e.trip_id = m.trip_id AND e.paid_by = m.user_id), 0)
             - COALESCE((SELECT SUM(s.share_amount * e.exchange_rate)
                         FROM expense_shares s JOIN expenses e ON e.expense_id = s.expense_id
                         WHERE e.trip_id = m.trip_id AND s.user_id = m.user_id), 0)
             + COALESCE((SELECT SUM(p.amount * p.exchange_rate) FROM payments p
                         WHERE p.trip_id = m.trip_id AND p.payer_id = m.user_id
                           AND p.status = 'confirmed'), 0)
             - COALESCE((SELECT SUM(p.amount * p.exchange_rate) FROM payments p
                         WHERE p.trip_id = m.trip_id AND p.receiver_id = m.user_id
                           AND p.status = 'confirmed'), 0) AS net
    ) b
    GROUP BY m.trip_id
    HAVING ABS(SUM(b.net)) >= 0.01
) off;

-- Consistency of the sample data: answered payments have responded_at, pending ones do not,
-- and a payment is recorded, edited (updated_at, NFR-10) and answered in this order.
SELECT CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END
       || '  responded_at is set exactly for answered payments, after updated_at (' || COUNT(*) || ' rows off)' AS result
FROM payments
WHERE (status = 'pending') <> (responded_at IS NULL)
   OR updated_at < created_at OR responded_at < updated_at;

ROLLBACK;
\echo 'Tests finished - all test data rolled back.'
