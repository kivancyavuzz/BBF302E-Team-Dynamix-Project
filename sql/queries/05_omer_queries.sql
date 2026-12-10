-- Team Dynamix - BBF 302E
-- Owner: Ömer Faruk Güveloğlu
-- Complex queries planned in Milestone 2 (Section 9): Q-01 (FR-21), Q-02 (FR-22),
-- Q-12 (a user's balances across all trips) and the payments waiting too long
-- for confirmation (reminder notifications, FR-25).
--
-- Run: psql -U postgres -d team_dynamix -f sql/queries/05_omer_queries.sql
-- In Flask, :trip_id / :user_id become psycopg2 %s placeholders.
--
-- Balance of a member in a trip, in the trip's base currency
-- (every amount is converted with its exchange_rate):
--   paid expenses - own shares + confirmed payments sent - confirmed payments received
--   > 0: the group owes the member, < 0: the member owes the group.
-- Pending and rejected payments do not count. In every trip the balances add up to 0.

\set ON_ERROR_STOP on
\pset footer off

-- Demo parameters: the demo user (ID 3) and the finished, not archived trip
-- with the most open debt (in TRY). Without expense data: the first such trip.
\set user_id 3
SELECT t.trip_id
FROM trips t
JOIN currencies c   ON c.currency_code = t.base_currency
JOIN trip_members m ON m.trip_id = t.trip_id
CROSS JOIN LATERAL (
    SELECT COALESCE((SELECT SUM(s.share_amount * e.exchange_rate)
                     FROM expense_shares s JOIN expenses e ON e.expense_id = s.expense_id
                     WHERE e.trip_id = t.trip_id AND s.user_id = m.user_id), 0)
         - COALESCE((SELECT SUM(e.amount * e.exchange_rate) FROM expenses e
                     WHERE e.trip_id = t.trip_id AND e.paid_by = m.user_id), 0)
         - COALESCE((SELECT SUM(p.amount * p.exchange_rate) FROM payments p
                     WHERE p.trip_id = t.trip_id AND p.payer_id = m.user_id
                       AND p.status = 'confirmed'), 0)
         + COALESCE((SELECT SUM(p.amount * p.exchange_rate) FROM payments p
                     WHERE p.trip_id = t.trip_id AND p.receiver_id = m.user_id
                       AND p.status = 'confirmed'), 0) AS debt
) d
WHERE t.status = 'active' AND t.end_date < CURRENT_DATE
GROUP BY t.trip_id, c.rate_to_try
ORDER BY SUM(GREATEST(d.debt, 0)) * c.rate_to_try DESC, t.trip_id
LIMIT 1 \gset
\echo 'user_id =' :user_id ', trip_id =' :trip_id

-- ---------------------------------------------------------------------
-- Q-01  Member balances of a trip
-- Four derived tables, each GROUP BY member: paid expenses, own shares,
-- confirmed payments sent and received. LEFT JOINs from trip_members keep
-- members who have none of them (0). CASE turns the sign into a label.
-- ---------------------------------------------------------------------
\echo '\nQ-01 Member balances of the trip'
SELECT u.full_name,
       m.member_role,
       ROUND(COALESCE(paid.amount, 0), 2)     AS paid,
       ROUND(COALESCE(owed.amount, 0), 2)     AS share,
       ROUND(COALESCE(sent.amount, 0), 2)     AS sent,
       ROUND(COALESCE(received.amount, 0), 2) AS received,
       ROUND(COALESCE(paid.amount, 0) - COALESCE(owed.amount, 0)
             + COALESCE(sent.amount, 0) - COALESCE(received.amount, 0), 2) AS balance,
       CASE WHEN ABS(COALESCE(paid.amount, 0) - COALESCE(owed.amount, 0)
                     + COALESCE(sent.amount, 0) - COALESCE(received.amount, 0)) < 0.01
                 THEN 'settled'
            WHEN COALESCE(paid.amount, 0) - COALESCE(owed.amount, 0)
                 + COALESCE(sent.amount, 0) - COALESCE(received.amount, 0) > 0
                 THEN 'gets money back'
            ELSE 'owes money' END              AS state,
       t.base_currency
FROM trip_members m
JOIN trips t ON t.trip_id = m.trip_id
JOIN users u ON u.user_id = m.user_id
LEFT JOIN (SELECT e.paid_by AS user_id, SUM(e.amount * e.exchange_rate) AS amount
           FROM expenses e WHERE e.trip_id = :trip_id
           GROUP BY e.paid_by) paid ON paid.user_id = m.user_id
LEFT JOIN (SELECT s.user_id, SUM(s.share_amount * e.exchange_rate) AS amount
           FROM expense_shares s JOIN expenses e ON e.expense_id = s.expense_id
           WHERE e.trip_id = :trip_id
           GROUP BY s.user_id) owed ON owed.user_id = m.user_id
LEFT JOIN (SELECT p.payer_id AS user_id, SUM(p.amount * p.exchange_rate) AS amount
           FROM payments p WHERE p.trip_id = :trip_id AND p.status = 'confirmed'
           GROUP BY p.payer_id) sent ON sent.user_id = m.user_id
LEFT JOIN (SELECT p.receiver_id AS user_id, SUM(p.amount * p.exchange_rate) AS amount
           FROM payments p WHERE p.trip_id = :trip_id AND p.status = 'confirmed'
           GROUP BY p.receiver_id) received ON received.user_id = m.user_id
WHERE m.trip_id = :trip_id
ORDER BY balance DESC, u.full_name;

-- ---------------------------------------------------------------------
-- Q-02  Settlement suggestions: who should pay whom
-- CTEs compute the balances; window functions (SUM ... OVER) line the
-- debtors and the creditors up on a number line by cumulative amount.
-- A self-join on overlapping intervals pairs them: the overlap is the
-- amount to pay. This needs at most (members - 1) payments.
-- A LEFT JOIN shows what the payer has already sent and is still pending.
-- ---------------------------------------------------------------------
\echo '\nQ-02 Settlement suggestions'
WITH balances AS (
    SELECT m.user_id,
           COALESCE((SELECT SUM(e.amount * e.exchange_rate) FROM expenses e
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
    FROM trip_members m
    WHERE m.trip_id = :trip_id
),
debtors AS (
    SELECT user_id, -net AS amount,
           SUM(-net) OVER (ORDER BY -net DESC, user_id) AS cum_end
    FROM balances WHERE net <= -0.01
),
creditors AS (
    SELECT user_id, net AS amount,
           SUM(net) OVER (ORDER BY net DESC, user_id) AS cum_end
    FROM balances WHERE net >= 0.01
),
pending AS (
    SELECT payer_id, receiver_id, SUM(amount * exchange_rate) AS amount
    FROM payments
    WHERE trip_id = :trip_id AND status = 'pending'
    GROUP BY payer_id, receiver_id
)
SELECT payer.full_name    AS payer,
       receiver.full_name AS receiver,
       ROUND(LEAST(d.cum_end, c.cum_end)
             - GREATEST(d.cum_end - d.amount, c.cum_end - c.amount), 2) AS amount,
       t.base_currency,
       ROUND(COALESCE(pe.amount, 0), 2)                                AS already_pending
FROM debtors d
JOIN creditors c
  ON d.cum_end - d.amount < c.cum_end
 AND c.cum_end - c.amount < d.cum_end                -- the intervals overlap
JOIN users payer    ON payer.user_id    = d.user_id
JOIN users receiver ON receiver.user_id = c.user_id
JOIN trips t        ON t.trip_id        = :trip_id
LEFT JOIN pending pe ON pe.payer_id = d.user_id AND pe.receiver_id = c.user_id
WHERE LEAST(d.cum_end, c.cum_end) - GREATEST(d.cum_end - d.amount, c.cum_end - c.amount) >= 0.01
ORDER BY amount DESC;

-- ---------------------------------------------------------------------
-- Q-12  A user's balances across all trips ("My money" page)
-- Correlated subqueries per trip; HAVING keeps only trips that are not
-- settled; two joins to currencies convert each trip's balance to the
-- user's preferred currency (base rate_to_try / preferred rate_to_try) and
-- a window function adds the user's total over all trips.
-- ---------------------------------------------------------------------
\echo '\nQ-12 Open balances of the user in all trips (in the preferred currency)'
SELECT t.name AS trip,
       t.status,
       ROUND(SUM(b.net), 2)                                       AS balance,
       t.base_currency,
       ROUND(SUM(b.net) * c.rate_to_try / pc.rate_to_try, 2)      AS balance_pref,
       ROUND(SUM(SUM(b.net) * c.rate_to_try / pc.rate_to_try) OVER (), 2) AS total_pref,
       u.preferred_currency,
       (SELECT COUNT(*) FROM payments p
        WHERE p.trip_id = t.trip_id AND p.receiver_id = :user_id
          AND p.status = 'pending')                          AS to_confirm
FROM trip_members m
JOIN trips t       ON t.trip_id = m.trip_id
JOIN currencies c  ON c.currency_code = t.base_currency
JOIN users u       ON u.user_id = m.user_id
JOIN currencies pc ON pc.currency_code = u.preferred_currency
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
WHERE m.user_id = :user_id
GROUP BY t.trip_id, t.name, t.status, t.base_currency, c.rate_to_try,
         pc.rate_to_try, u.preferred_currency
HAVING ABS(SUM(b.net)) >= 0.01
    OR (SELECT COUNT(*) FROM payments p
        WHERE p.trip_id = t.trip_id AND p.receiver_id = :user_id AND p.status = 'pending') > 0
ORDER BY t.start_date;

-- ---------------------------------------------------------------------
-- Payments waiting more than 3 days for confirmation
-- JOINs with the payer, the receiver and the trip; date arithmetic for
-- the waiting time; a window function counts the receiver's waiting payments;
-- NOT EXISTS skips receivers who were already reminded about the trip in the
-- last day. Flask turns each row into a reminder notification.
-- ---------------------------------------------------------------------
\echo '\nPayments waiting more than 3 days for confirmation'
SELECT p.payment_id,
       t.name                                    AS trip,
       payer.full_name                           AS payer,
       receiver.full_name                        AS receiver,
       p.amount, p.currency_code,
       CURRENT_DATE - p.created_at::DATE         AS days_waiting,
       COUNT(*) OVER (PARTITION BY p.receiver_id) AS receiver_open_payments
FROM payments p
JOIN trips t        ON t.trip_id        = p.trip_id
JOIN users payer    ON payer.user_id    = p.payer_id
JOIN users receiver ON receiver.user_id = p.receiver_id
WHERE p.status = 'pending'
  AND p.created_at < CURRENT_TIMESTAMP - INTERVAL '3 days'
  AND NOT EXISTS (SELECT 1 FROM notifications n
                  WHERE n.user_id = p.receiver_id AND n.trip_id = p.trip_id
                    AND n.notif_type = 'payment_to_confirm'
                    AND n.created_at > CURRENT_TIMESTAMP - INTERVAL '1 day')
ORDER BY days_waiting DESC, p.payment_id;

-- Check: in every trip the balances add up to 0 (no rows = correct).
-- Every payment adds to one member and subtracts from another, so this holds
-- exactly when the shares of the trip's expenses add up to the expenses.
\echo '\nCheck: trips whose balances do not add up to 0 (no rows = correct)'
SELECT e.trip_id,
       ROUND(SUM(e.amount * e.exchange_rate)
             - (SELECT SUM(s.share_amount * e2.exchange_rate)
                FROM expense_shares s JOIN expenses e2 ON e2.expense_id = s.expense_id
                WHERE e2.trip_id = e.trip_id), 2) AS difference
FROM expenses e
GROUP BY e.trip_id
HAVING ABS(SUM(e.amount * e.exchange_rate)
           - (SELECT SUM(s.share_amount * e2.exchange_rate)
              FROM expense_shares s JOIN expenses e2 ON e2.expense_id = s.expense_id
              WHERE e2.trip_id = e.trip_id)) >= 0.01;
