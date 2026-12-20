"""Raw SQL of the payments module (owner: Ömer Faruk Güveloğlu).

FR-21 balances of a trip (Q-01), FR-22 settlement suggestions (Q-02),
FR-23 record a payment and confirm / reject it, FR-24 edit or withdraw a
pending payment (payer or organizer), Q-12 the user's balances in all trips.
Every statement is the Flask version of
sql/crud/05_omer_payments_notifications_crud.sql or sql/queries/05_omer_queries.sql:
psql variables became psycopg2 placeholders (%(name)s), values are never put
into the SQL text (NFR-03).

Balance of a member in a trip, in the trip's base currency (every amount is
converted with the exchange rate stored on its row, NFR-10):
    paid expenses - own shares + confirmed payments sent - confirmed payments received
> 0: the group owes the member, < 0: the member owes the group.
Pending and rejected payments do not count.
"""

# The balance of member {m} (an alias with trip_id and user_id columns).
NET = """
  COALESCE((SELECT SUM(e.amount * e.exchange_rate) FROM expenses e
            WHERE e.trip_id = {m}.trip_id AND e.paid_by = {m}.user_id), 0)
- COALESCE((SELECT SUM(s.share_amount * e.exchange_rate)
            FROM expense_shares s JOIN expenses e ON e.expense_id = s.expense_id
            WHERE e.trip_id = {m}.trip_id AND s.user_id = {m}.user_id), 0)
+ COALESCE((SELECT SUM(p.amount * p.exchange_rate) FROM payments p
            WHERE p.trip_id = {m}.trip_id AND p.payer_id = {m}.user_id
              AND p.status = 'confirmed'), 0)
- COALESCE((SELECT SUM(p.amount * p.exchange_rate) FROM payments p
            WHERE p.trip_id = {m}.trip_id AND p.receiver_id = {m}.user_id
              AND p.status = 'confirmed'), 0)
"""

# The trip with the role of the logged-in user (NULL if not a member).
TRIP = """
SELECT t.trip_id, t.name, t.start_date, t.end_date, t.status, t.base_currency,
       c.symbol AS currency_symbol, c.rate_to_try,
       trip_local_now(t.trip_id)::date AS today,        -- the date where the trip is
       m.member_role AS my_role
FROM trips t
JOIN currencies c ON c.currency_code = t.base_currency
LEFT JOIN trip_members m ON m.trip_id = t.trip_id AND m.user_id = %(user_id)s
WHERE t.trip_id = %(trip_id)s
"""

# Concurrency: every change of a payment first locks its trip. FOR SHARE lets
# members write payments side by side, but waits for (and blocks) a transaction
# that removes a member (FOR UPDATE in the trips module) or archives the trip.
# The next statement then sees the new state, so no payment is written to
# somebody who has just left or in a trip that was just archived.
LOCK_TRIP = "SELECT trip_id FROM trips WHERE trip_id = %(trip_id)s FOR SHARE"

CURRENCIES = """
SELECT currency_code, name, symbol, rate_to_try
FROM currencies
ORDER BY currency_code = %(base)s DESC, currency_code
"""

# Members the user can pay: everybody else in the trip whose account is active.
RECEIVERS = """
SELECT u.user_id, u.full_name
FROM trip_members m
JOIN users u ON u.user_id = m.user_id
WHERE m.trip_id = %(trip_id)s AND u.user_id <> %(user_id)s AND u.is_active
ORDER BY u.full_name
"""

# ---------------------------------------------------------------------------
# Q-01  Member balances of a trip (FR-21)
# Four derived tables, each GROUP BY member: paid expenses, own shares,
# confirmed payments sent and received. LEFT JOINs from trip_members keep the
# members who have none of them (0). CASE turns the sign into a label.
# ---------------------------------------------------------------------------
BALANCES = """
SELECT u.user_id, u.full_name, u.is_active, m.member_role,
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
            ELSE 'owes money' END              AS state
FROM trip_members m
JOIN users u ON u.user_id = m.user_id
LEFT JOIN (SELECT e.paid_by AS user_id, SUM(e.amount * e.exchange_rate) AS amount
           FROM expenses e WHERE e.trip_id = %(trip_id)s
           GROUP BY e.paid_by) paid ON paid.user_id = m.user_id
LEFT JOIN (SELECT s.user_id, SUM(s.share_amount * e.exchange_rate) AS amount
           FROM expense_shares s JOIN expenses e ON e.expense_id = s.expense_id
           WHERE e.trip_id = %(trip_id)s
           GROUP BY s.user_id) owed ON owed.user_id = m.user_id
LEFT JOIN (SELECT p.payer_id AS user_id, SUM(p.amount * p.exchange_rate) AS amount
           FROM payments p WHERE p.trip_id = %(trip_id)s AND p.status = 'confirmed'
           GROUP BY p.payer_id) sent ON sent.user_id = m.user_id
LEFT JOIN (SELECT p.receiver_id AS user_id, SUM(p.amount * p.exchange_rate) AS amount
           FROM payments p WHERE p.trip_id = %(trip_id)s AND p.status = 'confirmed'
           GROUP BY p.receiver_id) received ON received.user_id = m.user_id
WHERE m.trip_id = %(trip_id)s
ORDER BY balance DESC, u.full_name
"""

# ---------------------------------------------------------------------------
# Q-02  Settlement suggestions: who should pay whom (FR-22)
# CTEs compute the balances; window functions (SUM ... OVER) line the debtors
# and the creditors up on a number line by cumulative amount. A self-join on
# overlapping intervals pairs them: the overlap is the amount to pay. This
# needs at most (members - 1) payments. A LEFT JOIN shows what the payer has
# already sent and is still pending.
# ---------------------------------------------------------------------------
SETTLEMENT = f"""
WITH balances AS (
    SELECT m.user_id, {NET.format(m='m')} AS net
    FROM trip_members m
    WHERE m.trip_id = %(trip_id)s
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
    WHERE trip_id = %(trip_id)s AND status = 'pending'
    GROUP BY payer_id, receiver_id
)
SELECT d.user_id           AS payer_id,
       payer.full_name     AS payer,
       c.user_id           AS receiver_id,
       receiver.full_name  AS receiver,
       receiver.is_active  AS receiver_active,
       ROUND(LEAST(d.cum_end, c.cum_end)
             - GREATEST(d.cum_end - d.amount, c.cum_end - c.amount), 2) AS amount,
       ROUND(COALESCE(pe.amount, 0), 2)                                AS already_pending
FROM debtors d
JOIN creditors c
  ON d.cum_end - d.amount < c.cum_end
 AND c.cum_end - c.amount < d.cum_end                -- the intervals overlap
JOIN users payer    ON payer.user_id    = d.user_id
JOIN users receiver ON receiver.user_id = c.user_id
LEFT JOIN pending pe ON pe.payer_id = d.user_id AND pe.receiver_id = c.user_id
WHERE LEAST(d.cum_end, c.cum_end) - GREATEST(d.cum_end - d.amount, c.cum_end - c.amount) >= 0.01
ORDER BY amount DESC
"""

# Payment history of a trip, newest first, with names; every amount is also
# shown in the trip's base currency. Optional status filter ('' = all).
TRIP_PAYMENTS = """
SELECT p.payment_id, p.payer_id, p.receiver_id,
       payer.full_name    AS payer,
       receiver.full_name AS receiver,
       p.amount, p.currency_code,
       ROUND(p.amount * p.exchange_rate, 2) AS in_base,
       p.payment_date, p.method, p.note, p.status, p.created_at, p.responded_at
FROM payments p
JOIN users payer    ON payer.user_id    = p.payer_id
JOIN users receiver ON receiver.user_id = p.receiver_id
WHERE p.trip_id = %(trip_id)s
  AND (%(status)s = '' OR p.status = %(status)s)
ORDER BY p.created_at DESC, p.payment_id DESC
"""

# Is the logged-in user an organizer of the payment's trip (FR-24)?
_ORGANIZER = """EXISTS (SELECT 1 FROM trip_members o
               WHERE o.trip_id = {p}.trip_id AND o.user_id = %(user_id)s
                 AND o.member_role = 'organizer')"""

# One payment with its trip; its payer, its receiver and the trip's organizers
# may see it.
PAYMENT_ONE = f"""
SELECT p.*, t.name AS trip_name, t.status AS trip_status, t.base_currency,
       trip_local_now(t.trip_id)::date AS today,
       payer.full_name AS payer, receiver.full_name AS receiver,
       {_ORGANIZER.format(p='p')} AS i_am_organizer
FROM payments p
JOIN trips t        ON t.trip_id        = p.trip_id
JOIN users payer    ON payer.user_id    = p.payer_id
JOIN users receiver ON receiver.user_id = p.receiver_id
WHERE p.payment_id = %(payment_id)s
  AND (%(user_id)s IN (p.payer_id, p.receiver_id) OR {_ORGANIZER.format(p='p')})
"""

# ---------------------------------------------------------------------------
# FR-23  CREATE: the logged-in user records a payment to another member.
# INSERT ... SELECT creates the row only if the trip is active and both users
# are members (a foreign key alone cannot check membership). The exchange
# rate to the trip's base currency is fixed at recording time from the
# currencies table (payment currency rate / base currency rate, NFR-10).
# The payment starts as 'pending' and does not change balances yet.
# ---------------------------------------------------------------------------
PAYMENT_INSERT = """
INSERT INTO payments (trip_id, payer_id, receiver_id, amount, currency_code,
                      exchange_rate, payment_date, method, note)
SELECT t.trip_id, %(user_id)s, %(receiver_id)s, %(amount)s, pay_cur.currency_code,
       ROUND(pay_cur.rate_to_try / base_cur.rate_to_try, 6),
       %(payment_date)s, %(method)s, %(note)s
FROM trips t
JOIN currencies base_cur ON base_cur.currency_code = t.base_currency
JOIN currencies pay_cur  ON pay_cur.currency_code  = %(currency_code)s
WHERE t.trip_id = %(trip_id)s AND t.status = 'active'
  AND EXISTS (SELECT 1 FROM trip_members m
              WHERE m.trip_id = t.trip_id AND m.user_id = %(user_id)s)
  AND EXISTS (SELECT 1 FROM trip_members m JOIN users u ON u.user_id = m.user_id
              WHERE m.trip_id = t.trip_id AND m.user_id = %(receiver_id)s AND u.is_active)
RETURNING payment_id, receiver_id, amount, currency_code, exchange_rate,
          ROUND(amount * exchange_rate, 2) AS in_base
"""

# FR-24  UPDATE (edit): the payer or an organizer of the trip, only while the
# payment is pending, only in an active trip. A confirmed payment is never
# changed; a mistake is corrected with a new payment in the other direction.
# The exchange rate is recalculated for the (new) currency; updated_at keeps the
# moment of the last edit (NFR-10), the answer has its own responded_at.
PAYMENT_UPDATE = f"""
UPDATE payments p
SET receiver_id   = %(receiver_id)s,
    amount        = %(amount)s,
    currency_code = pay_cur.currency_code,
    exchange_rate = ROUND(pay_cur.rate_to_try / base_cur.rate_to_try, 6),
    payment_date  = %(payment_date)s,
    method        = %(method)s,
    note          = %(note)s,
    updated_at    = CURRENT_TIMESTAMP
FROM trips t
JOIN currencies base_cur ON base_cur.currency_code = t.base_currency
JOIN currencies pay_cur  ON pay_cur.currency_code  = %(currency_code)s
WHERE p.payment_id = %(payment_id)s
  AND (p.payer_id = %(user_id)s OR {_ORGANIZER.format(p='p')})
  AND p.status = 'pending'
  AND t.trip_id = p.trip_id AND t.status = 'active'
  AND %(receiver_id)s <> p.payer_id
  AND EXISTS (SELECT 1 FROM trip_members m JOIN users u ON u.user_id = m.user_id
              WHERE m.trip_id = p.trip_id AND m.user_id = %(receiver_id)s AND u.is_active)
RETURNING p.payment_id, p.trip_id, p.payer_id, p.receiver_id, p.amount, p.currency_code
"""

# ---------------------------------------------------------------------------
# FR-23  UPDATE (confirm / reject): only the receiver, only a pending payment.
# One statement with a data-modifying CTE: the changed row is used to notify
# the payer, so both happen together or not at all. A second click changes
# 0 rows and notifies nobody. seen_amount / seen_currency are the values the
# receiver had on the screen: if the payer edited the payment in the meantime,
# 0 rows change, so nobody confirms an amount they never saw.
# ---------------------------------------------------------------------------
RESPOND = """
WITH answered AS (
    UPDATE payments p
    SET status = %(status)s, responded_at = CURRENT_TIMESTAMP
    FROM trips t
    WHERE p.payment_id = %(payment_id)s AND p.receiver_id = %(user_id)s
      AND p.status = 'pending'
      AND p.amount = %(seen_amount)s AND p.currency_code = %(seen_currency)s
      AND t.trip_id = p.trip_id AND t.status = 'active'
    RETURNING p.payment_id, p.trip_id, p.payer_id, p.receiver_id,
              p.amount, p.currency_code, t.name AS trip_name
)
INSERT INTO notifications (user_id, trip_id, notif_type, message)
SELECT a.payer_id, a.trip_id, 'payment_status',
       LEFT(u.full_name || CASE WHEN %(status)s = 'confirmed' THEN ' confirmed' ELSE ' rejected' END
            || ' your payment of ' || a.amount || ' ' || a.currency_code
            || ' in “' || a.trip_name || '”.', 255)
FROM answered a
JOIN users u ON u.user_id = a.receiver_id
RETURNING trip_id
"""

# FR-24  DELETE (withdraw): the payer or an organizer takes back a payment that
# is still pending. Confirmed and rejected payments are part of the history and stay.
PAYMENT_DELETE = f"""
DELETE FROM payments p
USING trips t
WHERE p.payment_id = %(payment_id)s
  AND (p.payer_id = %(user_id)s OR {_ORGANIZER.format(p='p')})
  AND p.status = 'pending'
  AND t.trip_id = p.trip_id AND t.status = 'active'
RETURNING p.payment_id, p.trip_id, p.payer_id, p.receiver_id, p.amount, p.currency_code
"""

# ---------------------------------------------------------------------------
# Q-12  The user's balances across all trips ("My money" page)
# A LATERAL subquery computes the balance per trip in the trip's base currency;
# two joins to currencies convert it to the user's preferred currency
# (base rate_to_try / preferred rate_to_try). The filter keeps trips that are
# not settled or have payments to answer; a window function adds the total
# over all trips.
# ---------------------------------------------------------------------------
MY_BALANCES = f"""
SELECT *, ROUND(SUM(balance_pref) OVER (), 2) AS total_pref
FROM (
    SELECT t.trip_id, t.name AS trip, t.status, t.start_date, t.base_currency,
           me.preferred_currency,
           ROUND(b.net, 2)                                         AS balance,
           ROUND(b.net * base_cur.rate_to_try / pref_cur.rate_to_try, 2) AS balance_pref,
           (SELECT COUNT(*) FROM payments p
            WHERE p.trip_id = t.trip_id AND p.receiver_id = m.user_id
              AND p.status = 'pending')                            AS to_confirm
    FROM trip_members m
    JOIN users me           ON me.user_id = m.user_id
    JOIN trips t            ON t.trip_id = m.trip_id
    JOIN currencies base_cur ON base_cur.currency_code = t.base_currency
    JOIN currencies pref_cur ON pref_cur.currency_code = me.preferred_currency
    CROSS JOIN LATERAL (SELECT {NET.format(m='m')} AS net) b
    WHERE m.user_id = %(user_id)s
) q
WHERE ABS(balance) >= 0.01 OR to_confirm > 0
ORDER BY start_date DESC
"""

# The user's preferred currency (header of the "My money" page).
PREFERRED_CURRENCY = """
SELECT preferred_currency FROM users WHERE user_id = %(user_id)s
"""

# Payments waiting for the user's answer (FR-23), oldest first.
TO_CONFIRM = """
SELECT p.payment_id, p.trip_id, t.name AS trip, t.status AS trip_status,
       u.full_name AS payer, p.amount, p.currency_code,
       ROUND(p.amount * p.exchange_rate, 2) AS in_base, t.base_currency,
       p.payment_date, p.method, p.note, p.created_at
FROM payments p
JOIN trips t ON t.trip_id = p.trip_id
JOIN users u ON u.user_id = p.payer_id
WHERE p.receiver_id = %(user_id)s AND p.status = 'pending'
ORDER BY p.created_at
"""

# The user's own payments that still wait for the receiver. days_waiting
# and can_remind drive the reminder button: a receiver can be reminded after
# 3 days, at most once a day per trip (same rule as the reminder query in
# sql/queries/05_omer_queries.sql).
SENT_PENDING = """
SELECT p.payment_id, p.trip_id, t.name AS trip, t.status AS trip_status,
       u.full_name AS receiver, p.amount, p.currency_code,
       p.payment_date, p.created_at,
       CURRENT_DATE - p.created_at::DATE AS days_waiting,
       p.created_at < CURRENT_TIMESTAMP - INTERVAL '3 days'
       AND NOT EXISTS (SELECT 1 FROM notifications n
                       WHERE n.user_id = p.receiver_id AND n.trip_id = p.trip_id
                         AND n.notif_type = 'payment_to_confirm'
                         AND n.created_at > CURRENT_TIMESTAMP - INTERVAL '1 day') AS can_remind
FROM payments p
JOIN trips t ON t.trip_id = p.trip_id
JOIN users u ON u.user_id = p.receiver_id
WHERE p.payer_id = %(user_id)s AND p.status = 'pending'
ORDER BY p.created_at
"""

# Reminder (FR-25): one notification to the receiver, written only if the payment is
# still pending, older than 3 days and nobody reminded them in the last day.
REMIND = """
INSERT INTO notifications (user_id, trip_id, notif_type, message)
SELECT p.receiver_id, p.trip_id, 'payment_to_confirm',
       LEFT('Reminder: ' || payer.full_name || ' is waiting for you to confirm '
            || p.amount || ' ' || p.currency_code || ' in “' || t.name || '”.', 255)
FROM payments p
JOIN trips t     ON t.trip_id = p.trip_id
JOIN users payer ON payer.user_id = p.payer_id
WHERE p.payment_id = %(payment_id)s AND p.payer_id = %(user_id)s
  AND p.status = 'pending' AND t.status = 'active'
  AND p.created_at < CURRENT_TIMESTAMP - INTERVAL '3 days'
  AND NOT EXISTS (SELECT 1 FROM notifications n
                  WHERE n.user_id = p.receiver_id AND n.trip_id = p.trip_id
                    AND n.notif_type = 'payment_to_confirm'
                    AND n.created_at > CURRENT_TIMESTAMP - INTERVAL '1 day')
RETURNING notification_id
"""

# Number of payments waiting for the user's answer (navigation bar).
TO_CONFIRM_COUNT = """
SELECT COUNT(*) AS n FROM payments
WHERE receiver_id = %(user_id)s AND status = 'pending'
"""
