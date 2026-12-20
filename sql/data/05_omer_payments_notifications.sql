-- Team Dynamix - BBF 302E
-- Owner: Ömer Faruk Güveloğlu
-- Sample data for: payments, notifications
--
-- Run AFTER the data of users and currencies (01), trips and members (02),
-- activities and reservations (03) and expenses with their shares (04):
--   psql -U postgres -d team_dynamix -f sql/data/05_omer_payments_notifications.sql
--
-- The rows are generated from the data that already exists, so they always
-- agree with the rest of the database:
--   * payments settle the real balances of each trip. The balance of a member
--     is paid - owed + sent - received, all in the trip's base currency
--     (amount * exchange_rate); only confirmed payments count.
--     Archived trips are settled completely, past trips mostly (some payments
--     are still pending or not made yet), ongoing trips only partly, and
--     upcoming trips have no payments.
--   * payer and receiver are always members of the same trip, never the same person.
--   * notifications are created for invitations, expenses, payments,
--     reservations and removed activities, at the time the event happened.
-- The data is a snapshot of 2026-12-02 12:00; nothing is dated after that.

\set ON_ERROR_STOP on

-- Stop with a clear message if the tables this script depends on are empty.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM trips) OR NOT EXISTS (SELECT 1 FROM trip_members) THEN
        RAISE EXCEPTION 'Load the trips data (02) first.';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM expenses) OR NOT EXISTS (SELECT 1 FROM expense_shares) THEN
        RAISE EXCEPTION 'Load the expenses data (04) first: payments are generated from the balances.';
    END IF;
    IF EXISTS (SELECT 1 FROM payments) THEN
        RAISE EXCEPTION 'payments is not empty: rebuild with sql/schema.sql, then load the data files in order.';
    END IF;
END $$;

BEGIN;

-- ---------------------------------------------------------------------------
-- 1) payments
--    Balances -> settlement suggestions -> payments.
--    Settlement: debtors and creditors of a trip are each lined up on a number
--    line by their cumulative amounts; where a debtor's interval overlaps a
--    creditor's interval, the debtor pays the creditor the overlap. This
--    settles every trip with at most (members - 1) payments.
-- ---------------------------------------------------------------------------
WITH params AS (
    SELECT TIMESTAMP '2026-12-02 12:00:00' AS now_ts, DATE '2026-12-02' AS today
),
balances AS (
    SELECT m.trip_id, m.user_id,
           COALESCE((SELECT SUM(e.amount * e.exchange_rate) FROM expenses e
                     WHERE e.trip_id = m.trip_id AND e.paid_by = m.user_id), 0)
         - COALESCE((SELECT SUM(s.share_amount * e.exchange_rate)
                     FROM expense_shares s JOIN expenses e ON e.expense_id = s.expense_id
                     WHERE e.trip_id = m.trip_id AND s.user_id = m.user_id), 0) AS net
    FROM trip_members m
),
debtors AS (
    SELECT trip_id, user_id, -net AS amount,
           SUM(-net) OVER (PARTITION BY trip_id ORDER BY -net DESC, user_id) AS cum_end
    FROM balances WHERE net < -0.005
),
creditors AS (
    SELECT trip_id, user_id, net AS amount,
           SUM(net) OVER (PARTITION BY trip_id ORDER BY net DESC, user_id) AS cum_end
    FROM balances WHERE net > 0.005
),
suggestions AS (
    SELECT d.trip_id, d.user_id AS payer_id, c.user_id AS receiver_id,
           ROUND(LEAST(d.cum_end, c.cum_end)
                 - GREATEST(d.cum_end - d.amount, c.cum_end - c.amount), 2) AS amount,
           ROW_NUMBER() OVER (PARTITION BY d.trip_id ORDER BY d.cum_end, c.cum_end) AS k
    FROM debtors d
    JOIN creditors c
      ON c.trip_id = d.trip_id
     AND d.cum_end - d.amount < c.cum_end
     AND c.cum_end - c.amount < d.cum_end
),
planned AS (
    -- phase of the trip on the snapshot date decides how much is paid back
    SELECT s.*, t.name AS trip_name, t.base_currency, t.start_date, t.end_date, t.archived_at,
           cur.rate_to_try AS base_rate,
           CASE WHEN t.status = 'archived'   THEN 'archived'
                WHEN t.end_date < p.today    THEN 'past'
                WHEN t.start_date <= p.today THEN 'ongoing'
                ELSE 'upcoming' END AS phase,
           p.now_ts, p.today
    FROM suggestions s
    JOIN trips t ON t.trip_id = s.trip_id
    JOIN currencies cur ON cur.currency_code = t.base_currency
    CROSS JOIN params p
    WHERE s.amount > 0
),
rows AS (
    -- archived trips: every suggestion paid and confirmed
    SELECT trip_id, payer_id, receiver_id, amount, base_currency AS cur, 1::NUMERIC AS rate,
           LEAST(end_date + 1 + (k % 4)::INT, archived_at::DATE - 1) AS pay_date,
           'confirmed' AS status, k, phase, trip_name, now_ts, archived_at AS limit_ts
    FROM planned WHERE phase = 'archived'
    UNION ALL
    -- archived trips: one earlier attempt with a wrong amount that was rejected
    SELECT trip_id, payer_id, receiver_id, ROUND(amount * 1.10, 2), base_currency, 1,
           end_date + 1, 'rejected', k, phase, trip_name, now_ts, archived_at
    FROM planned WHERE phase = 'archived' AND k = 1
    UNION ALL
    -- past trips: most confirmed, some still waiting for the receiver, some not paid yet
    SELECT trip_id, payer_id, receiver_id, amount, base_currency, 1,
           end_date + 1 + ((trip_id + k) % 6)::INT,
           CASE WHEN (trip_id + k) % 5 = 1 THEN 'pending' ELSE 'confirmed' END,
           k, phase, trip_name, now_ts, now_ts
    FROM planned WHERE phase = 'past' AND (trip_id + k) % 5 <> 0
    UNION ALL
    -- ongoing trips: the largest debt is half paid back; paid in TRY when the trip
    -- uses another currency (exchange_rate converts TRY to the trip's currency)
    SELECT trip_id, payer_id, receiver_id,
           CASE WHEN base_currency = 'TRY' THEN ROUND(amount / 2, 2)
                ELSE ROUND(amount / 2 * base_rate, 2) END,
           'TRY',
           CASE WHEN base_currency = 'TRY' THEN 1 ELSE ROUND(1 / base_rate, 6) END,
           LEAST(start_date + 1, today),
           CASE WHEN trip_id % 2 = 0 THEN 'confirmed' ELSE 'pending' END,
           k, phase, trip_name, now_ts, now_ts
    FROM planned WHERE phase = 'ongoing' AND k = 1
),
timed AS (
    SELECT r.*,
           LEAST(r.pay_date + TIME '09:00' + ((r.trip_id * 37 + r.k * 53) % 600) * INTERVAL '1 minute',
                 r.now_ts - INTERVAL '2 hours') AS created_ts
    FROM rows r
)
INSERT INTO payments (trip_id, payer_id, receiver_id, amount, currency_code, exchange_rate,
                      payment_date, method, note, status, created_at, updated_at, responded_at)
SELECT trip_id, payer_id, receiver_id, amount, cur, rate,
       created_ts::DATE AS payment_date,
       (ARRAY['bank_transfer', 'cash', 'bank_transfer', 'card', 'other'])[(trip_id + k) % 5 + 1],
       CASE WHEN status = 'rejected' THEN 'Sent the wrong amount, will send it again.'
            WHEN phase = 'ongoing'   THEN 'First half now, the rest after the trip.'
            WHEN (trip_id + k) % 5 = 4 THEN 'Paid back over dinner.'
            WHEN (trip_id + k) % 3 = 0 THEN 'Settling up for ' || trip_name || '.' END,
       status,
       created_ts,
       created_ts,                               -- updated_at: never edited
       CASE WHEN status = 'pending' THEN NULL
            ELSE LEAST(created_ts + ((trip_id * 11 + k * 29) % 900 + 15) * INTERVAL '1 minute',
                       limit_ts - INTERVAL '1 hour', now_ts) END
FROM timed
ORDER BY created_ts;

-- ---------------------------------------------------------------------------
-- 2) notifications
--    One row per event and recipient. Older notifications are read; recent
--    ones, and the ones that still need an answer, are unread.
-- ---------------------------------------------------------------------------
WITH params AS (
    SELECT TIMESTAMP '2026-12-02 12:00:00' AS now_ts
),
recent_trips AS (
    -- detailed trip notifications are kept for trips that are not over for
    -- more than 30 days, as an app would clean up old ones
    SELECT t.* FROM trips t, params p
    WHERE t.status = 'active' AND t.end_date >= p.now_ts::DATE - 30
),
events (user_id, trip_id, notif_type, message, is_read, created_at) AS (
    -- invitations (FR-09): unread while the invitation is still pending
    SELECT i.invited_user_id, i.trip_id, 'invitation',
           u.full_name || ' invited you to "' || t.name || '".',
           i.status <> 'pending', i.sent_at
    FROM trip_invitations i
    JOIN trips t ON t.trip_id = i.trip_id
    JOIN users u ON u.user_id = i.invited_by
    UNION ALL
    -- expenses: every other member of the trip is told about a new expense
    -- (skipped if the expense data already created these notifications)
    SELECT m.user_id, e.trip_id, 'expense_added',
           LEFT(u.full_name || ' added "' || e.description || '" ('
                || e.amount || ' ' || e.currency_code || ').', 255),
           FALSE, LEAST(e.created_at, e.expense_date + TIME '21:00')
    FROM expenses e
    JOIN recent_trips t ON t.trip_id = e.trip_id
    JOIN users u ON u.user_id = e.paid_by
    JOIN trip_members m ON m.trip_id = e.trip_id AND m.user_id <> e.paid_by
    WHERE NOT EXISTS (SELECT 1 FROM notifications WHERE notif_type = 'expense_added')
    UNION ALL
    -- edited expenses
    SELECT m.user_id, e.trip_id, 'expense_changed',
           LEFT(u.full_name || ' changed the expense "' || e.description || '".', 255),
           FALSE, LEAST(e.updated_at, e.expense_date + TIME '22:30')
    FROM expenses e
    JOIN recent_trips t ON t.trip_id = e.trip_id
    JOIN users u ON u.user_id = e.created_by
    JOIN trip_members m ON m.trip_id = e.trip_id AND m.user_id <> e.created_by
    WHERE e.updated_at > e.created_at + INTERVAL '1 minute'
      AND NOT EXISTS (SELECT 1 FROM notifications WHERE notif_type = 'expense_changed')
    UNION ALL
    -- payments: the receiver has to confirm or reject (unread while pending)
    SELECT p.receiver_id, p.trip_id, 'payment_to_confirm',
           u.full_name || ' says they paid you ' || p.amount || ' ' || p.currency_code
           || '. Please confirm or reject it.',
           p.status <> 'pending', p.created_at
    FROM payments p
    JOIN users u ON u.user_id = p.payer_id
    UNION ALL
    -- payments: the payer hears the answer
    SELECT p.payer_id, p.trip_id, 'payment_status',
           u.full_name || ' ' || p.status || ' your payment of ' || p.amount || ' '
           || p.currency_code || '.',
           FALSE, p.responded_at
    FROM payments p
    JOIN users u ON u.user_id = p.receiver_id
    WHERE p.status IN ('confirmed', 'rejected')
    UNION ALL
    -- reservations (FR-14): the other members hear when a booking is confirmed or cancelled
    SELECT m.user_id, r.trip_id, 'reservation_status',
           'The ' || r.reservation_type || ' booking at ' || r.provider || ' is '
           || r.status || '.',
           FALSE,
           -- about ten days before the booking starts, but not before the trip
           -- was created and not after the snapshot
           LEAST(CASE WHEN r.start_datetime - INTERVAL '10 days' < (SELECT now_ts FROM params)
                      THEN GREATEST(t.created_at + INTERVAL '1 day',
                                    r.start_datetime - INTERVAL '10 days')
                      ELSE t.created_at + INTERVAL '1 day' END
                 + (r.reservation_id % 48) * INTERVAL '1 hour',
                 (SELECT now_ts FROM params) - (r.reservation_id % 20 + 3) * INTERVAL '1 hour')
    FROM reservations r
    JOIN recent_trips t ON t.trip_id = r.trip_id
    JOIN trip_members m ON m.trip_id = r.trip_id AND m.user_id <> r.created_by
    WHERE r.status IN ('confirmed', 'cancelled')
    UNION ALL
    -- removed activities: the activity row no longer exists, only the notice does
    SELECT m.user_id, t.trip_id, 'activity_deleted',
           u.full_name || ' removed "' || x.title || '" from the plan of "' || t.name || '".',
           FALSE,
           LEAST(t.created_at + INTERVAL '5 days', (SELECT now_ts FROM params) - INTERVAL '5 hours')
    FROM recent_trips t
    JOIN users u ON u.user_id = t.created_by
    JOIN trip_members m ON m.trip_id = t.trip_id AND m.user_id <> t.created_by
    CROSS JOIN LATERAL (SELECT (ARRAY['Sunset boat tour', 'Cooking class', 'Bike tour'])
                               [t.trip_id % 3 + 1] AS title) x
    WHERE t.trip_id % 3 = 0
)
INSERT INTO notifications (user_id, trip_id, notif_type, message, is_read, created_at)
SELECT e.user_id, e.trip_id, e.notif_type, e.message,
       -- anything older than three days has been read, unless it still needs an answer
       e.is_read OR (e.created_at < p.now_ts - INTERVAL '3 days'
                     AND e.notif_type NOT IN ('invitation', 'payment_to_confirm')),
       e.created_at
FROM events e, params p
WHERE e.created_at <= p.now_ts
ORDER BY e.created_at;

COMMIT;

-- Summary
SELECT 'payments' AS table_name, COUNT(*) AS row_count FROM payments
UNION ALL SELECT 'notifications', COUNT(*) FROM notifications;

SELECT status, COUNT(*) AS payments FROM payments GROUP BY status ORDER BY status;
SELECT notif_type, COUNT(*) AS notifications,
       COUNT(*) FILTER (WHERE NOT is_read) AS unread
FROM notifications GROUP BY notif_type ORDER BY notif_type;
