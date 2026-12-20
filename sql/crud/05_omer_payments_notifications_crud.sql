-- Team Dynamix - BBF 302E
-- Owner: Ömer Faruk Güveloğlu
-- Raw SQL CRUD operations for: payments, notifications
--
-- Demo: psql -U postgres -d team_dynamix -f sql/crud/05_omer_payments_notifications_crud.sql
-- Everything runs inside one transaction that is ROLLED BACK at the end,
-- so the demo can be repeated and leaves the sample data unchanged.
-- Needs the sample data of 01 and 02; with 04 and 05 loaded the balances
-- and the inbox below also show the sample expenses and payments.
--
-- In Flask the same statements are sent with psycopg2 placeholders, e.g.
--   cur.execute("UPDATE payments SET status = 'confirmed', responded_at = CURRENT_TIMESTAMP "
--               "WHERE payment_id = %s AND receiver_id = %s AND status = 'pending'",
--               (payment_id, session['user_id']))
-- Values below come from psql variables (:payer_id, :new_payment_id, ...) instead.
--
-- Balance of a member in a trip, in the trip's base currency:
--   paid expenses - own shares + confirmed payments sent - confirmed payments received
-- (> 0: the group owes the member, < 0: the member owes the group).

\set ON_ERROR_STOP on
\pset footer off

BEGIN;

-- Demo users: in the demo account's latest active trip that has already
-- started, the member who owes the most pays the demo account back.
SELECT 3 AS receiver_id \gset
SELECT t.trip_id, t.name AS trip_name, t.base_currency
FROM trips t
JOIN trip_members m ON m.trip_id = t.trip_id AND m.user_id = :receiver_id
WHERE t.status = 'active' AND t.start_date <= CURRENT_DATE
ORDER BY t.start_date DESC
LIMIT 1 \gset

-- Balances of the trip's members (the same formula as the balance query in
-- sql/queries/05_omer_queries.sql). A temporary view, so the demo can look
-- at the balances before and after; it disappears with the ROLLBACK.
CREATE TEMP VIEW demo_balances AS
SELECT m.user_id, u.full_name,
       ROUND(  COALESCE((SELECT SUM(e.amount * e.exchange_rate) FROM expenses e
                         WHERE e.trip_id = m.trip_id AND e.paid_by = m.user_id), 0)
             - COALESCE((SELECT SUM(s.share_amount * e.exchange_rate)
                         FROM expense_shares s JOIN expenses e ON e.expense_id = s.expense_id
                         WHERE e.trip_id = m.trip_id AND s.user_id = m.user_id), 0)
             + COALESCE((SELECT SUM(p.amount * p.exchange_rate) FROM payments p
                         WHERE p.trip_id = m.trip_id AND p.payer_id = m.user_id
                           AND p.status = 'confirmed'), 0)
             - COALESCE((SELECT SUM(p.amount * p.exchange_rate) FROM payments p
                         WHERE p.trip_id = m.trip_id AND p.receiver_id = m.user_id
                           AND p.status = 'confirmed'), 0), 2) AS balance
FROM trip_members m
JOIN users u ON u.user_id = m.user_id
WHERE m.trip_id = :trip_id;

-- payer: the member with the lowest balance; amount: what the payer owes,
-- but not more than the demo account gets back (50.00 if there is no such
-- debt yet, e.g. before the expense data is loaded).
SELECT p.user_id AS payer_id,
       CASE WHEN p.balance <= -1 AND r.balance >= 1 THEN LEAST(-p.balance, r.balance)
            ELSE 50.00 END AS full_amount
FROM demo_balances p
JOIN demo_balances r ON r.user_id = :receiver_id
WHERE p.user_id <> :receiver_id
ORDER BY p.balance, p.user_id
LIMIT 1 \gset
SELECT ROUND(:full_amount * 0.9, 2) AS typo_amount \gset
SELECT MIN(user_id) AS outsider_id FROM users u
WHERE u.is_active AND NOT EXISTS (SELECT 1 FROM trip_members m
                                  WHERE m.trip_id = :trip_id AND m.user_id = u.user_id) \gset
\echo 'Demo trip:' :trip_id :'trip_name' '(' :base_currency ')  payer:' :payer_id ' receiver:' :receiver_id ' amount:' :full_amount

SELECT user_id, full_name, balance AS balance_before
FROM demo_balances WHERE user_id IN (:payer_id, :receiver_id) ORDER BY balance;

-- =====================================================================
-- payments
-- =====================================================================

-- CREATE: the payer records a payment in the trip's currency - by mistake
-- 10% less than the debt (corrected in the UPDATE below).
-- INSERT ... SELECT only creates the row if the trip is active and both
-- users are members of it; the new payment starts as 'pending'.
-- The receiver is notified in the same transaction.
INSERT INTO payments (trip_id, payer_id, receiver_id, amount, currency_code,
                      exchange_rate, payment_date, method, note)
SELECT t.trip_id, :payer_id, :receiver_id, :typo_amount, t.base_currency,
       1, CURRENT_DATE, 'bank_transfer', 'Paying back my share.'
FROM trips t
WHERE t.trip_id = :trip_id AND t.status = 'active'
  AND EXISTS (SELECT 1 FROM trip_members m WHERE m.trip_id = t.trip_id AND m.user_id = :payer_id)
  AND EXISTS (SELECT 1 FROM trip_members m WHERE m.trip_id = t.trip_id AND m.user_id = :receiver_id)
RETURNING payment_id, amount, currency_code, status \gset new_
\echo 'CREATE payment ->' :new_payment_id

INSERT INTO notifications (user_id, trip_id, notif_type, message)
SELECT p.receiver_id, p.trip_id, 'payment_to_confirm',
       u.full_name || ' says they paid you ' || p.amount || ' ' || p.currency_code
       || '. Please confirm or reject it.'
FROM payments p
JOIN users u ON u.user_id = p.payer_id
WHERE p.payment_id = :new_payment_id
RETURNING notification_id, user_id, message;

-- CREATE in another currency: 1000 TRY paid for a trip in another currency.
-- exchange_rate converts the payment into the trip's base currency
-- (TRY rate / base currency rate), so balances stay in one currency.
INSERT INTO payments (trip_id, payer_id, receiver_id, amount, currency_code,
                      exchange_rate, payment_date, method)
SELECT t.trip_id, :payer_id, :receiver_id, 1000.00, 'TRY',
       ROUND(try_cur.rate_to_try / base_cur.rate_to_try, 6), CURRENT_DATE, 'cash'
FROM trips t
JOIN currencies base_cur ON base_cur.currency_code = t.base_currency
JOIN currencies try_cur  ON try_cur.currency_code = 'TRY'
WHERE t.trip_id = :trip_id
RETURNING payment_id AS second_payment_id, amount, currency_code, exchange_rate,
          ROUND(amount * exchange_rate, 2) AS in_base_currency \gset

-- CREATE refused by the WHERE clause: the receiver is not a member of the
-- trip, so INSERT ... SELECT inserts 0 rows.
INSERT INTO payments (trip_id, payer_id, receiver_id, amount, currency_code,
                      exchange_rate, payment_date, method)
SELECT t.trip_id, :payer_id, :outsider_id, 50.00, t.base_currency, 1, CURRENT_DATE, 'cash'
FROM trips t
WHERE t.trip_id = :trip_id
  AND EXISTS (SELECT 1 FROM trip_members m WHERE m.trip_id = t.trip_id AND m.user_id = :outsider_id)
RETURNING payment_id;

-- CREATE with CHECKs: paying yourself is rejected by CHECK (receiver_id <> payer_id),
-- a zero amount by CHECK (amount > 0), an unknown method by the CHECK on method.
-- The savepoints keep the demo transaction alive.
\set ON_ERROR_STOP off
SAVEPOINT self_payment;
INSERT INTO payments (trip_id, payer_id, receiver_id, amount, currency_code,
                      exchange_rate, payment_date, method)
VALUES (:trip_id, :payer_id, :payer_id, 10.00, :'base_currency', 1, CURRENT_DATE, 'cash');
ROLLBACK TO SAVEPOINT self_payment;
SAVEPOINT zero_amount;
INSERT INTO payments (trip_id, payer_id, receiver_id, amount, currency_code,
                      exchange_rate, payment_date, method)
VALUES (:trip_id, :payer_id, :receiver_id, 0, :'base_currency', 1, CURRENT_DATE, 'cash');
ROLLBACK TO SAVEPOINT zero_amount;
SAVEPOINT bad_method;
INSERT INTO payments (trip_id, payer_id, receiver_id, amount, currency_code,
                      exchange_rate, payment_date, method)
VALUES (:trip_id, :payer_id, :receiver_id, 10.00, :'base_currency', 1, CURRENT_DATE, 'crypto');
ROLLBACK TO SAVEPOINT bad_method;
\set ON_ERROR_STOP on

-- READ: payment history of the trip with names, newest first; every amount
-- is also shown in the trip's base currency.
SELECT p.payment_id, payer.full_name AS payer, receiver.full_name AS receiver,
       p.amount, p.currency_code,
       ROUND(p.amount * p.exchange_rate, 2) AS in_base_currency,
       p.method, p.status, p.payment_date
FROM payments p
JOIN users payer    ON payer.user_id    = p.payer_id
JOIN users receiver ON receiver.user_id = p.receiver_id
WHERE p.trip_id = :trip_id
ORDER BY p.created_at DESC, p.payment_id DESC
LIMIT 8;

-- READ: payments waiting for the receiver's answer (shown after login).
SELECT p.payment_id, t.name AS trip, u.full_name AS from_user,
       p.amount, p.currency_code, p.created_at
FROM payments p
JOIN trips t ON t.trip_id = p.trip_id
JOIN users u ON u.user_id = p.payer_id
WHERE p.receiver_id = :receiver_id AND p.status = 'pending'
ORDER BY p.created_at;

-- UPDATE (edit, FR-24): the payer corrects the amount. The payer or an
-- organizer of the trip may edit, and only while the payment is still pending.
-- (:payer_id is the user doing the change; in Flask it is the logged-in user.)
UPDATE payments
SET amount = :full_amount, note = 'Paying back my share (corrected).',
    updated_at = CURRENT_TIMESTAMP
WHERE payment_id = :new_payment_id AND status = 'pending'
  AND (payer_id = :payer_id
       OR EXISTS (SELECT 1 FROM trip_members o
                  WHERE o.trip_id = payments.trip_id AND o.user_id = :payer_id
                    AND o.member_role = 'organizer'))
RETURNING payment_id, amount, note;

-- UPDATE (confirm): only the receiver may confirm, and only a pending payment.
-- One statement with a data-modifying CTE: the confirmed row is used to
-- notify the payer, so both happen together or not at all.
WITH confirmed AS (
    UPDATE payments
    SET status = 'confirmed', responded_at = CURRENT_TIMESTAMP
    WHERE payment_id = :new_payment_id AND receiver_id = :receiver_id AND status = 'pending'
    RETURNING payment_id, trip_id, payer_id, receiver_id, amount, currency_code
)
INSERT INTO notifications (user_id, trip_id, notif_type, message)
SELECT c.payer_id, c.trip_id, 'payment_status',
       u.full_name || ' confirmed your payment of ' || c.amount || ' ' || c.currency_code || '.'
FROM confirmed c
JOIN users u ON u.user_id = c.receiver_id
RETURNING notification_id, user_id, message;

-- UPDATE again: a payment that is already confirmed cannot be confirmed,
-- rejected or edited any more - 0 rows.
UPDATE payments
SET status = 'rejected', responded_at = CURRENT_TIMESTAMP
WHERE payment_id = :new_payment_id AND receiver_id = :receiver_id AND status = 'pending'
RETURNING payment_id;

-- UPDATE (reject): the receiver rejects the TRY payment. Rejected payments
-- stay in the history but do not change any balance.
UPDATE payments
SET status = 'rejected', responded_at = CURRENT_TIMESTAMP
WHERE payment_id = :second_payment_id AND receiver_id = :receiver_id AND status = 'pending'
RETURNING payment_id, status, responded_at;

-- UPDATE with a CHECK: status must be pending, confirmed or rejected.
\set ON_ERROR_STOP off
SAVEPOINT bad_status;
UPDATE payments SET status = 'done' WHERE payment_id = :new_payment_id;
ROLLBACK TO SAVEPOINT bad_status;
\set ON_ERROR_STOP on

-- Balances after: only the confirmed payment moved them (one of the two is
-- now settled); the rejected TRY payment did not change anything.
SELECT user_id, full_name, balance AS balance_after
FROM demo_balances WHERE user_id IN (:payer_id, :receiver_id) ORDER BY balance;

-- DELETE (FR-24): the payer (or an organizer) withdraws a payment. Only a
-- pending payment can be deleted; the confirmed one is part of the balance
-- history - 0 rows. A mistake is corrected with a payment in the other direction.
DELETE FROM payments
WHERE payment_id = :new_payment_id AND status = 'pending'
  AND (payer_id = :payer_id
       OR EXISTS (SELECT 1 FROM trip_members o
                  WHERE o.trip_id = payments.trip_id AND o.user_id = :payer_id
                    AND o.member_role = 'organizer'))
RETURNING payment_id;

-- DELETE a pending payment: a new one is recorded and withdrawn again.
INSERT INTO payments (trip_id, payer_id, receiver_id, amount, currency_code,
                      exchange_rate, payment_date, method)
VALUES (:trip_id, :payer_id, :receiver_id, 30.00, :'base_currency', 1, CURRENT_DATE, 'card')
RETURNING payment_id AS withdrawn_id \gset
DELETE FROM payments
WHERE payment_id = :withdrawn_id AND status = 'pending'
  AND (payer_id = :payer_id
       OR EXISTS (SELECT 1 FROM trip_members o
                  WHERE o.trip_id = payments.trip_id AND o.user_id = :payer_id
                    AND o.member_role = 'organizer'))
RETURNING payment_id, amount, status;

-- DELETE of a trip that has payments is refused by ON DELETE RESTRICT on
-- payments.trip_id: a trip with money history is archived, not deleted (FR-07).
-- A new trip without expenses is used, so the error comes from payments and
-- not from expenses (also RESTRICT); the savepoint removes it again.
\set ON_ERROR_STOP off
SAVEPOINT delete_trip;
INSERT INTO trips (name, start_date, end_date, base_currency, created_by)
VALUES ('Payment demo trip', CURRENT_DATE + 30, CURRENT_DATE + 33, :'base_currency', :receiver_id)
RETURNING trip_id AS empty_trip_id \gset
INSERT INTO trip_members (trip_id, user_id, member_role)
VALUES (:empty_trip_id, :receiver_id, 'organizer'), (:empty_trip_id, :payer_id, 'member');
INSERT INTO payments (trip_id, payer_id, receiver_id, amount, currency_code,
                      exchange_rate, payment_date, method, status, responded_at)
VALUES (:empty_trip_id, :payer_id, :receiver_id, 40.00, :'base_currency', 1,
        CURRENT_DATE, 'cash', 'confirmed', CURRENT_TIMESTAMP);
DELETE FROM trips WHERE trip_id = :empty_trip_id;
ROLLBACK TO SAVEPOINT delete_trip;
\set ON_ERROR_STOP on

-- =====================================================================
-- notifications
-- =====================================================================

-- CREATE: notifications are written by the application together with the
-- event (see the payment statements above). trip_id is optional.
INSERT INTO notifications (user_id, trip_id, notif_type, message)
VALUES (:receiver_id, :trip_id, 'expense_added',
        'A new expense was added to "' || :'trip_name' || '".')
RETURNING notification_id AS extra_notification_id \gset

-- CREATE with a CHECK: notif_type must be one of the seven known types.
\set ON_ERROR_STOP off
SAVEPOINT bad_type;
INSERT INTO notifications (user_id, notif_type, message)
VALUES (:receiver_id, 'hello', 'Unknown type');
ROLLBACK TO SAVEPOINT bad_type;
\set ON_ERROR_STOP on

-- READ: the bell icon - number of unread notifications per type.
SELECT notif_type, COUNT(*) AS unread
FROM notifications
WHERE user_id = :receiver_id AND NOT is_read
GROUP BY notif_type
ORDER BY unread DESC, notif_type;

-- READ: the inbox, newest first. LEFT JOIN because trip_id may be NULL.
SELECT n.notification_id, n.notif_type, t.name AS trip, n.message, n.is_read, n.created_at
FROM notifications n
LEFT JOIN trips t ON t.trip_id = n.trip_id
WHERE n.user_id = :receiver_id
ORDER BY n.created_at DESC, n.notification_id DESC
LIMIT 10;

-- UPDATE: open one notification. The user_id condition makes sure a user
-- can only change their own notifications.
UPDATE notifications
SET is_read = TRUE
WHERE notification_id = :extra_notification_id AND user_id = :receiver_id
RETURNING notification_id, is_read;

-- UPDATE: "mark all as read".
UPDATE notifications
SET is_read = TRUE
WHERE user_id = :receiver_id AND NOT is_read;

SELECT COUNT(*) FILTER (WHERE NOT is_read) AS unread_left, COUNT(*) AS total
FROM notifications WHERE user_id = :receiver_id;

-- DELETE: the user clears read notifications older than 30 days.
DELETE FROM notifications
WHERE user_id = :receiver_id AND is_read
  AND created_at < CURRENT_TIMESTAMP - INTERVAL '30 days'
RETURNING notification_id, notif_type, created_at;

-- DELETE: one notification.
DELETE FROM notifications
WHERE notification_id = :extra_notification_id AND user_id = :receiver_id
RETURNING notification_id;

ROLLBACK;
\echo 'Demo finished - all changes rolled back.'
