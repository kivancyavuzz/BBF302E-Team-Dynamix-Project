-- Team Dynamix - BBF 302E
-- Owner: Rabia Yıldız
-- Constraint validation tests for: expenses, expense_shares
--
-- Run after the schema and the sample data (01 - 05):
--   psql -U postgres -d team_dynamix -f sql/tests/04_rabia_constraint_tests.sql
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

-- Own test trip (demo user 3 and a fresh user u) with an activity, a reservation,
-- an expense linked to both, and two shares that add up to the amount.
SELECT category_id AS cat FROM expense_categories ORDER BY category_id LIMIT 1 \gset
SELECT activity_type_id AS atype FROM activity_types ORDER BY activity_type_id LIMIT 1 \gset
INSERT INTO users (full_name, email, password_hash)
VALUES ('Expense Test User', 'expense.test@example.com', 'x')
RETURNING user_id AS u \gset
INSERT INTO trips (name, start_date, end_date, base_currency, created_by)
VALUES ('Expenses test trip', DATE '2027-08-01', DATE '2027-08-05', 'TRY', 3)
RETURNING trip_id AS t \gset
INSERT INTO trip_members (trip_id, user_id, member_role)
VALUES (:t, 3, 'organizer');
INSERT INTO activities (trip_id, activity_type_id, created_by, title, activity_date)
VALUES (:t, :atype, 3, 'Boat tour', DATE '2027-08-02')
RETURNING activity_id AS act \gset
INSERT INTO reservations (trip_id, activity_id, created_by, reservation_type,
                          provider, start_datetime, cost, currency_code, status)
VALUES (:t, :act, 3, 'ticket', 'Bosphorus Ferry', TIMESTAMP '2027-08-02 10:00:00',
        200.00, 'TRY', 'confirmed')
RETURNING reservation_id AS res \gset
INSERT INTO expenses (trip_id, category_id, paid_by, created_by, activity_id,
                      reservation_id, description, amount, currency_code,
                      exchange_rate, expense_date, split_method)
VALUES (:t, :cat, :u, 3, :act, :res, 'Ferry tickets', 200.00, 'TRY', 1,
        DATE '2027-08-02', 'equal')
RETURNING expense_id AS exp \gset
INSERT INTO expense_shares (expense_id, user_id, share_amount)
VALUES (:exp, 3, 100.00), (:exp, :u, 100.00);

\set cols 'INSERT INTO expenses (trip_id, category_id, paid_by, created_by, description, amount, currency_code, exchange_rate, expense_date, split_method) VALUES '

SELECT r AS result FROM (VALUES
-- foreign keys (23503)
 (pg_temp.expect('FK expenses.trip_id: unknown trip',
   format(:'cols' || '(999999, %s, 3, 3, %L, 50, %L, 1, DATE %L, %L)',
          :cat, 'Lunch', 'TRY', '2027-08-02', 'equal'), '23503')),
 (pg_temp.expect('FK expenses.category_id: unknown category',
   format(:'cols' || '(%s, 999999, 3, 3, %L, 50, %L, 1, DATE %L, %L)',
          :t, 'Lunch', 'TRY', '2027-08-02', 'equal'), '23503')),
 (pg_temp.expect('FK expenses.paid_by: unknown user',
   format(:'cols' || '(%s, %s, 999999, 3, %L, 50, %L, 1, DATE %L, %L)',
          :t, :cat, 'Lunch', 'TRY', '2027-08-02', 'equal'), '23503')),
 (pg_temp.expect('FK expenses.created_by: unknown user',
   format(:'cols' || '(%s, %s, 3, 999999, %L, 50, %L, 1, DATE %L, %L)',
          :t, :cat, 'Lunch', 'TRY', '2027-08-02', 'equal'), '23503')),
 (pg_temp.expect('FK expenses.currency_code: unknown currency',
   format(:'cols' || '(%s, %s, 3, 3, %L, 50, %L, 1, DATE %L, %L)',
          :t, :cat, 'Lunch', 'XYZ', '2027-08-02', 'equal'), '23503')),
 (pg_temp.expect('FK expenses.activity_id: unknown activity',
   format('INSERT INTO expenses (trip_id, category_id, paid_by, created_by, activity_id, description, amount, currency_code, exchange_rate, expense_date, split_method) VALUES (%s, %s, 3, 3, 999999, %L, 50, %L, 1, DATE %L, %L)',
          :t, :cat, 'Lunch', 'TRY', '2027-08-02', 'equal'), '23503')),
 (pg_temp.expect('FK expenses.reservation_id: unknown reservation',
   format('INSERT INTO expenses (trip_id, category_id, paid_by, created_by, reservation_id, description, amount, currency_code, exchange_rate, expense_date, split_method) VALUES (%s, %s, 3, 3, 999999, %L, 50, %L, 1, DATE %L, %L)',
          :t, :cat, 'Lunch', 'TRY', '2027-08-02', 'equal'), '23503')),
 (pg_temp.expect('FK expense_shares.expense_id: unknown expense',
   'INSERT INTO expense_shares (expense_id, user_id, share_amount) VALUES (999999, 3, 10)', '23503')),
 (pg_temp.expect('FK expense_shares.user_id: unknown user',
   format('INSERT INTO expense_shares (expense_id, user_id, share_amount) VALUES (%s, 999999, 10)', :exp), '23503')),
 (pg_temp.expect('RESTRICT: a trip with expenses cannot be deleted (FR-07)',
   format('DELETE FROM trips WHERE trip_id = %s', :t), '23503')),
 (pg_temp.expect('NO ACTION: a used expense category cannot be deleted',
   format('DELETE FROM expense_categories WHERE category_id = %s', :cat), '23503')),
 (pg_temp.expect('NO ACTION: a user with expenses cannot be deleted',
   format('DELETE FROM users WHERE user_id = %s', :u), '23503')),
-- UNIQUE and composite PK (23505)
 (pg_temp.expect('UNIQUE expenses.reservation_id: a reservation becomes an expense only once (FR-15)',
   format('INSERT INTO expenses (trip_id, category_id, paid_by, created_by, reservation_id, description, amount, currency_code, exchange_rate, expense_date, split_method) VALUES (%s, %s, 3, 3, %s, %L, 200, %L, 1, DATE %L, %L)',
          :t, :cat, :res, 'Duplicate conversion', 'TRY', '2027-08-02', 'equal'), '23505')),
 (pg_temp.expect('PK expense_shares (expense_id, user_id): one share per member',
   format('INSERT INTO expense_shares (expense_id, user_id, share_amount) VALUES (%s, 3, 50)', :exp), '23505')),
-- CHECK constraints (23514)
 (pg_temp.expect('CHECK expenses.amount > 0 (zero refused)',
   format(:'cols' || '(%s, %s, 3, 3, %L, 0, %L, 1, DATE %L, %L)',
          :t, :cat, 'Free', 'TRY', '2027-08-02', 'equal'), '23514')),
 (pg_temp.expect('CHECK expenses.amount > 0 (negative refused)',
   format('UPDATE expenses SET amount = -10 WHERE expense_id = %s', :exp), '23514')),
 (pg_temp.expect('CHECK expenses.exchange_rate > 0',
   format(:'cols' || '(%s, %s, 3, 3, %L, 50, %L, 0, DATE %L, %L)',
          :t, :cat, 'Lunch', 'TRY', '2027-08-02', 'equal'), '23514')),
 (pg_temp.expect('CHECK expenses.split_method in (equal, exact, percentage)',
   format(:'cols' || '(%s, %s, 3, 3, %L, 50, %L, 1, DATE %L, %L)',
          :t, :cat, 'Lunch', 'TRY', '2027-08-02', 'custom'), '23514')),
 (pg_temp.expect('CHECK expense_shares.share_amount >= 0 (negative refused)',
   format('UPDATE expense_shares SET share_amount = -1 WHERE expense_id = %s AND user_id = 3', :exp), '23514')),
-- data types (22003 numeric_value_out_of_range, 22001 string_data_right_truncation)
 (pg_temp.expect('NUMERIC(12,2): amount too large',
   format(:'cols' || '(%s, %s, 3, 3, %L, 10000000000, %L, 1, DATE %L, %L)',
          :t, :cat, 'Too large', 'TRY', '2027-08-02', 'equal'), '22003')),
 (pg_temp.expect('VARCHAR(200): description too long',
   format(:'cols' || '(%s, %s, 3, 3, %L, 50, %L, 1, DATE %L, %L)',
          :t, :cat, repeat('x', 201), 'TRY', '2027-08-02', 'equal'), '22001')),
-- NOT NULL (23502)
 (pg_temp.expect('NOT NULL expenses.description',
   format(:'cols' || '(%s, %s, 3, 3, NULL, 50, %L, 1, DATE %L, %L)',
          :t, :cat, 'TRY', '2027-08-02', 'equal'), '23502')),
 (pg_temp.expect('NOT NULL expenses.amount',
   format(:'cols' || '(%s, %s, 3, 3, %L, NULL, %L, 1, DATE %L, %L)',
          :t, :cat, 'Lunch', 'TRY', '2027-08-02', 'equal'), '23502')),
 (pg_temp.expect('NOT NULL expenses.expense_date',
   format(:'cols' || '(%s, %s, 3, 3, %L, 50, %L, 1, NULL, %L)',
          :t, :cat, 'Lunch', 'TRY', 'equal'), '23502')),
 (pg_temp.expect('NOT NULL expense_shares.share_amount',
   format('UPDATE expense_shares SET share_amount = NULL WHERE expense_id = %s AND user_id = 3', :exp), '23502')),
-- IDENTITY (428C9 generated_always)
 (pg_temp.expect('GENERATED ALWAYS: expense_id cannot be set by hand',
   format('INSERT INTO expenses (expense_id, trip_id, category_id, paid_by, created_by, description, amount, currency_code, exchange_rate, expense_date, split_method) VALUES (1, %s, %s, 3, 3, %L, 50, %L, 1, DATE %L, %L)',
          :t, :cat, 'Lunch', 'TRY', '2027-08-02', 'equal'), '428C9'))
) AS v(r);

-- Zero share is allowed by CHECK (share_amount >= 0).
UPDATE expense_shares SET share_amount = 0.00 WHERE expense_id = :exp AND user_id = :u;
UPDATE expense_shares SET share_amount = 200.00 WHERE expense_id = :exp AND user_id = 3;
SELECT 'PASS  CHECK expense_shares.share_amount >= 0 accepts 0.00' AS result;

-- ON DELETE SET NULL on expenses.activity_id: deleting the activity keeps the expense.
DELETE FROM activities WHERE activity_id = :act;
SELECT CASE WHEN COUNT(*) = 1 AND MIN(activity_id) IS NULL THEN 'PASS' ELSE 'FAIL' END
       || '  SET NULL: expense kept, activity link cleared' AS result
FROM expenses WHERE expense_id = :exp;

-- ON DELETE SET NULL on expenses.reservation_id: deleting the reservation keeps the expense.
DELETE FROM reservations WHERE reservation_id = :res;
SELECT CASE WHEN COUNT(*) = 1 AND MIN(reservation_id) IS NULL THEN 'PASS' ELSE 'FAIL' END
       || '  SET NULL: expense kept, reservation link cleared' AS result
FROM expenses WHERE expense_id = :exp;

-- ON DELETE CASCADE on expense_shares.expense_id: deleting the expense removes its shares.
DELETE FROM expenses WHERE expense_id = :exp;
SELECT CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END
       || '  CASCADE removed the shares of a deleted expense' AS result
FROM expense_shares WHERE expense_id = :exp;

-- Consistency of the sample data: shares of every expense add up to its amount (NFR-04).
SELECT CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END
       || '  shares add up to expense amount in every expense (' || COUNT(*) || ' rows off)' AS result
FROM expenses e
WHERE e.amount <> COALESCE((SELECT SUM(s.share_amount) FROM expense_shares s
                            WHERE s.expense_id = e.expense_id), 0);

-- Consistency of the sample data: every share belongs to a member of that trip.
SELECT CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END
       || '  every expense share belongs to a trip member (' || COUNT(*) || ' rows off)' AS result
FROM expense_shares s
JOIN expenses e ON e.expense_id = s.expense_id
WHERE NOT EXISTS (SELECT 1 FROM trip_members m
                  WHERE m.trip_id = e.trip_id AND m.user_id = s.user_id);

-- Consistency of the sample data: every expense date lies inside its trip dates.
SELECT CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END
       || '  every expense date is within its trip dates (' || COUNT(*) || ' rows off)' AS result
FROM expenses e
JOIN trips t ON t.trip_id = e.trip_id
WHERE e.expense_date NOT BETWEEN t.start_date AND t.end_date;

ROLLBACK;
\echo 'Tests finished - all test data rolled back.'
