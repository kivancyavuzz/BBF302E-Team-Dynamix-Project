-- Team Dynamix - BBF 302E
-- Owner: Rabia Yıldız
-- Raw SQL CRUD operations for: expenses, expense_shares
-- (FR-16 - FR-19, plus UNIQUE reservation check for FR-15)
--
-- Demo: psql -U postgres -d team_dynamix -f sql/crud/04_rabia_expenses_crud.sql
-- Everything runs inside one transaction that is ROLLED BACK at the end,
-- so the demo can be repeated and leaves the sample data unchanged.
-- Two steps fail on purpose to show the constraints; their ERROR lines are
-- expected and are undone with ROLLBACK TO SAVEPOINT.
--
-- In Flask the same statements are sent with psycopg2 placeholders, e.g.
--   cur.execute("INSERT INTO expenses (...) VALUES (%s, %s, ...) RETURNING expense_id", (...))
-- and the expense, its shares and the sum check run on one connection
-- before a single commit (NFR-04). Values below come from psql variables.

\set ON_ERROR_STOP on
\pset footer off

BEGIN;

-- Pick an active trip with an organizer and at least two plain members.
SELECT t.trip_id, t.base_currency, t.start_date
FROM trips t
WHERE t.status = 'active'
  AND EXISTS (SELECT 1 FROM trip_members m
              WHERE m.trip_id = t.trip_id AND m.member_role = 'organizer')
  AND (SELECT COUNT(*) FROM trip_members m
       WHERE m.trip_id = t.trip_id AND m.member_role = 'member') >= 2
ORDER BY t.trip_id LIMIT 1 \gset
SELECT MIN(user_id) FILTER (WHERE member_role = 'member')    AS user_id,
       MAX(user_id) FILTER (WHERE member_role = 'member')    AS other_user_id,
       MIN(user_id) FILTER (WHERE member_role = 'organizer') AS organizer_id
FROM trip_members WHERE trip_id = :trip_id \gset
SELECT category_id FROM expense_categories WHERE name = 'Food & Drinks' \gset
\echo 'Demo trip:' :trip_id ' user:' :user_id ' other member:' :other_user_id ' organizer:' :organizer_id

-- =====================================================================
-- CREATE: record an expense with its split (FR-16, FR-17)
-- =====================================================================

-- CREATE (FR-16): a member records a dinner paid in EUR. The exchange rate
-- to the trip base currency is taken from currencies and stored with the
-- expense, so later rate changes do not change old reports (NFR-10).
INSERT INTO expenses (trip_id, category_id, paid_by, created_by, description, amount,
                      currency_code, exchange_rate, expense_date, split_method)
SELECT :trip_id, :category_id, :user_id, :user_id, 'Dinner at the harbour', 100.00,
       c.currency_code, ROUND(c.rate_to_try / b.rate_to_try, 6), DATE :'start_date', 'equal'
FROM currencies c, currencies b
WHERE c.currency_code = 'EUR' AND b.currency_code = :'base_currency'
RETURNING expense_id \gset new_
\echo 'CREATE expense ->' :new_expense_id

-- CREATE (FR-17): equal split between all trip members. amount / n is
-- rounded down to the cent and the cents left over go to the first members,
-- so the shares add up exactly to the amount.
INSERT INTO expense_shares (expense_id, user_id, share_amount)
SELECT e.expense_id, m.user_id,
       (FLOOR(e.amount * 100 / n.cnt)
        + CASE WHEN ROW_NUMBER() OVER (ORDER BY m.user_id)
                    <= e.amount * 100 - FLOOR(e.amount * 100 / n.cnt) * n.cnt
               THEN 1 ELSE 0 END) / 100
FROM expenses e
JOIN trip_members m ON m.trip_id = e.trip_id
CROSS JOIN LATERAL (SELECT COUNT(*) AS cnt FROM trip_members x
                    WHERE x.trip_id = e.trip_id) n
WHERE e.expense_id = :new_expense_id
RETURNING user_id, share_amount;

-- Check (NFR-04): Flask runs this before COMMIT and rolls back if ok is false.
SELECT e.amount, SUM(s.share_amount) AS shares_total, e.amount = SUM(s.share_amount) AS ok
FROM expenses e JOIN expense_shares s ON s.expense_id = e.expense_id
WHERE e.expense_id = :new_expense_id
GROUP BY e.amount;

-- Notify the participants (FR-16); the recorder does not notify themselves.
INSERT INTO notifications (user_id, trip_id, notif_type, message)
SELECT s.user_id, e.trip_id, 'expense_added',
       LEFT(u.full_name || ' added "' || e.description || '" - your share is '
            || s.share_amount || ' ' || e.currency_code, 255)
FROM expenses e
JOIN expense_shares s ON s.expense_id = e.expense_id
JOIN users u          ON u.user_id = e.created_by
WHERE e.expense_id = :new_expense_id AND s.user_id <> e.created_by
RETURNING user_id, message;

-- CREATE (FR-17): a taxi shared by percentage (40 / 30 / 30). Only the
-- resulting amounts are stored; the last share takes the rounding rest.
INSERT INTO expenses (trip_id, category_id, paid_by, created_by, description, amount,
                      currency_code, exchange_rate, expense_date, split_method)
SELECT :trip_id, c.category_id, :organizer_id, :user_id, 'Taxi to the airport', 47.35,
       :'base_currency', 1, DATE :'start_date', 'percentage'
FROM expense_categories c WHERE c.name = 'Transport'
RETURNING expense_id \gset pct_
WITH pct (user_id, percent, pos) AS (
    VALUES (:user_id, 40, 1), (:other_user_id, 30, 2), (:organizer_id, 30, 3)
), calc AS (
    SELECT e.expense_id, e.amount, p.user_id, p.pos,
           ROUND(e.amount * p.percent / 100, 2) AS share
    FROM pct p CROSS JOIN expenses e
    WHERE e.expense_id = :pct_expense_id
)
INSERT INTO expense_shares (expense_id, user_id, share_amount)
SELECT expense_id, user_id,
       CASE WHEN pos = 3 THEN amount - SUM(share) FILTER (WHERE pos < 3) OVER ()
            ELSE share END
FROM calc
RETURNING user_id, share_amount;

-- A wrong exact split is refused: 50.00 + 40.00 is not 120.00, so the
-- check fails and everything since the savepoint is undone.
SAVEPOINT wrong_split;
INSERT INTO expenses (trip_id, category_id, paid_by, created_by, description, amount,
                      currency_code, exchange_rate, expense_date, split_method)
VALUES (:trip_id, :category_id, :user_id, :user_id, 'Groceries', 120.00,
        :'base_currency', 1, DATE :'start_date', 'exact')
RETURNING expense_id \gset bad_
INSERT INTO expense_shares (expense_id, user_id, share_amount)
VALUES (:bad_expense_id, :user_id, 50.00), (:bad_expense_id, :other_user_id, 40.00);
SELECT e.amount = COALESCE(SUM(s.share_amount), 0) AS split_ok
FROM expenses e LEFT JOIN expense_shares s ON s.expense_id = e.expense_id
WHERE e.expense_id = :bad_expense_id
GROUP BY e.amount \gset
\if :split_ok
    \echo 'Shares add up - COMMIT allowed'
\else
    \echo 'Shares do not add up to the amount - ROLLBACK'
    ROLLBACK TO SAVEPOINT wrong_split;
\endif
SELECT COUNT(*) AS wrong_expense_left FROM expenses WHERE expense_id = :bad_expense_id;

-- FR-15: a reservation can be converted only once. Converting an already
-- converted reservation again fails on UNIQUE (reservation_id).
SELECT reservation_id AS converted_reservation_id
FROM expenses WHERE reservation_id IS NOT NULL
ORDER BY expense_id LIMIT 1 \gset
SAVEPOINT second_conversion;
\set ON_ERROR_STOP off
INSERT INTO expenses (trip_id, category_id, paid_by, created_by, reservation_id,
                      description, amount, currency_code, exchange_rate,
                      expense_date, split_method)
SELECT r.trip_id, e.category_id, r.created_by, r.created_by, r.reservation_id,
       'Converted again', r.cost, r.currency_code, e.exchange_rate,
       r.start_datetime::date, 'equal'
FROM reservations r JOIN expenses e ON e.reservation_id = r.reservation_id
WHERE r.reservation_id = :converted_reservation_id;
\set ON_ERROR_STOP on
ROLLBACK TO SAVEPOINT second_conversion;

-- =====================================================================
-- READ: list, filter and open expenses (FR-18)
-- =====================================================================

-- READ: expenses of the trip with filters and pagination. A filter set to
-- NULL is switched off, exactly like passing None from Flask:
--   ... AND (%s IS NULL OR e.category_id = %s) ...
\set f_category  :category_id
\set f_payer     NULL
\set f_member    :user_id
\set page_size   5
\set page_offset 0
SELECT e.expense_id, e.expense_date, e.description, c.name AS category,
       u.full_name AS paid_by, e.amount, e.currency_code,
       ROUND(e.amount * e.exchange_rate, 2) AS amount_in_base,
       my.share_amount AS my_share,
       COUNT(*) OVER () AS total_rows
FROM expenses e
JOIN expense_categories c ON c.category_id = e.category_id
JOIN users u              ON u.user_id = e.paid_by
LEFT JOIN expense_shares my ON my.expense_id = e.expense_id AND my.user_id = :user_id
WHERE e.trip_id = :trip_id
  AND (:f_category::INTEGER IS NULL OR e.category_id = :f_category::INTEGER)
  AND (:f_payer::INTEGER    IS NULL OR e.paid_by     = :f_payer::INTEGER)
  AND e.expense_date BETWEEN DATE :'start_date' AND DATE :'start_date' + 6
  AND (:f_member::INTEGER IS NULL
       OR EXISTS (SELECT 1 FROM expense_shares s
                  WHERE s.expense_id = e.expense_id AND s.user_id = :f_member::INTEGER))
ORDER BY e.expense_date DESC, e.expense_id DESC
LIMIT :page_size OFFSET :page_offset;

-- READ: one expense with its participants and shares (expense detail page).
SELECT u.full_name, s.share_amount, e.currency_code,
       ROUND(100 * s.share_amount / e.amount, 1) AS percent
FROM expense_shares s
JOIN expenses e ON e.expense_id = s.expense_id
JOIN users u    ON u.user_id = s.user_id
WHERE s.expense_id = :pct_expense_id
ORDER BY s.share_amount DESC, u.full_name;

-- =====================================================================
-- UPDATE: edit an expense and its split (FR-19)
-- =====================================================================

-- UPDATE: the creator corrects the amount and now splits it between two
-- members. Allowed only for the creator or an organizer, and only while the
-- trip is active (archived trips are read-only).
UPDATE expenses e
SET amount = 130.00, split_method = 'exact', updated_at = CURRENT_TIMESTAMP
WHERE e.expense_id = :new_expense_id
  AND (e.created_by = :user_id
       OR EXISTS (SELECT 1 FROM trip_members m
                  WHERE m.trip_id = e.trip_id AND m.user_id = :user_id
                    AND m.member_role = 'organizer'))
  AND EXISTS (SELECT 1 FROM trips t WHERE t.trip_id = e.trip_id AND t.status = 'active')
RETURNING expense_id, amount, split_method, updated_at;

-- Notify everyone affected: the old participants and the new ones.
INSERT INTO notifications (user_id, trip_id, notif_type, message)
SELECT x.user_id, e.trip_id, 'expense_changed',
       LEFT('"' || e.description || '" was changed - please check your share', 255)
FROM expenses e
JOIN (SELECT user_id FROM expense_shares WHERE expense_id = :new_expense_id
      UNION SELECT :user_id UNION SELECT :other_user_id) x ON x.user_id <> :user_id
WHERE e.expense_id = :new_expense_id
RETURNING user_id;

-- The old shares are replaced by the new split, then checked again (NFR-04).
DELETE FROM expense_shares WHERE expense_id = :new_expense_id;
INSERT INTO expense_shares (expense_id, user_id, share_amount)
VALUES (:new_expense_id, :user_id, 75.00), (:new_expense_id, :other_user_id, 55.00);
SELECT e.amount, SUM(s.share_amount) AS shares_total, e.amount = SUM(s.share_amount) AS ok
FROM expenses e JOIN expense_shares s ON s.expense_id = e.expense_id
WHERE e.expense_id = :new_expense_id
GROUP BY e.amount;

-- UPDATE refused: a member who is neither the creator nor an organizer
-- gets 0 rows back.
UPDATE expenses e
SET amount = 1.00, updated_at = CURRENT_TIMESTAMP
WHERE e.expense_id = :new_expense_id
  AND (e.created_by = :other_user_id
       OR EXISTS (SELECT 1 FROM trip_members m
                  WHERE m.trip_id = e.trip_id AND m.user_id = :other_user_id
                    AND m.member_role = 'organizer'))
  AND EXISTS (SELECT 1 FROM trips t WHERE t.trip_id = e.trip_id AND t.status = 'active')
RETURNING expense_id;

-- UPDATE refused: after the trip is archived even the creator gets 0 rows.
SAVEPOINT archived_trip;
UPDATE trips SET status = 'archived', archived_at = CURRENT_TIMESTAMP
WHERE trip_id = :trip_id;
UPDATE expenses e
SET amount = 1.00, updated_at = CURRENT_TIMESTAMP
WHERE e.expense_id = :new_expense_id
  AND (e.created_by = :user_id
       OR EXISTS (SELECT 1 FROM trip_members m
                  WHERE m.trip_id = e.trip_id AND m.user_id = :user_id
                    AND m.member_role = 'organizer'))
  AND EXISTS (SELECT 1 FROM trips t WHERE t.trip_id = e.trip_id AND t.status = 'active')
RETURNING expense_id;
ROLLBACK TO SAVEPOINT archived_trip;

-- =====================================================================
-- DELETE (FR-19, FR-07)
-- =====================================================================

-- DELETE: the participants are notified and the expense is deleted in one
-- statement (same permission rules as UPDATE). The CTE still sees the shares,
-- which are then removed by ON DELETE CASCADE.
WITH deleted AS (
    DELETE FROM expenses e
    WHERE e.expense_id = :pct_expense_id
      AND (e.created_by = :user_id
           OR EXISTS (SELECT 1 FROM trip_members m
                      WHERE m.trip_id = e.trip_id AND m.user_id = :user_id
                        AND m.member_role = 'organizer'))
      AND EXISTS (SELECT 1 FROM trips t WHERE t.trip_id = e.trip_id AND t.status = 'active')
    RETURNING e.expense_id, e.trip_id, e.description
)
INSERT INTO notifications (user_id, trip_id, notif_type, message)
SELECT s.user_id, d.trip_id, 'expense_changed',
       LEFT('"' || d.description || '" was deleted', 255)
FROM deleted d
JOIN expense_shares s ON s.expense_id = d.expense_id
WHERE s.user_id <> :user_id
RETURNING user_id, message;
SELECT (SELECT COUNT(*) FROM expenses       WHERE expense_id = :pct_expense_id) AS expense_left,
       (SELECT COUNT(*) FROM expense_shares WHERE expense_id = :pct_expense_id) AS shares_left;

-- FR-07: a trip with expenses cannot be deleted (ON DELETE RESTRICT), it can
-- only be archived. The DELETE below fails on the expenses foreign key.
SAVEPOINT delete_trip;
\set ON_ERROR_STOP off
DELETE FROM trips WHERE trip_id = :trip_id;
\set ON_ERROR_STOP on
ROLLBACK TO SAVEPOINT delete_trip;

ROLLBACK;
\echo 'Demo finished - all changes rolled back.'
