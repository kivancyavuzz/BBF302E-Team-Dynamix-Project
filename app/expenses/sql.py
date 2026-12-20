"""Raw SQL of the expenses module (owner: Rabia Yıldız).

FR-16 record an expense, FR-17 split it (equal / exact / percentage),
FR-18 list, filter and open expenses, FR-19 edit or delete an expense,
FR-20 reports (Q-03, Q-04 and the member's own spending per category).
Every statement is the Flask version of sql/crud/04_rabia_expenses_crud.sql or
sql/queries/04_rabia_queries.sql: psql variables became psycopg2 placeholders
(%(name)s), values are never put into the SQL text (NFR-03).

Every amount is converted to the trip's base currency with the exchange rate
stored on the expense at recording time (NFR-10), so old reports never change.
The rule "the shares of an expense add up to its amount" is checked with
SHARES_CHECK inside the same transaction as the INSERT / UPDATE (NFR-04).
"""

# The trip with the role of the logged-in user (NULL if not a member).
TRIP = """
SELECT t.trip_id, t.name, t.start_date, t.end_date, t.status, t.base_currency,
       m.member_role AS my_role
FROM trips t
LEFT JOIN trip_members m ON m.trip_id = t.trip_id AND m.user_id = %(user_id)s
WHERE t.trip_id = %(trip_id)s
"""

# Lock the trip in share mode while recording, editing or deleting an expense
# so a member leaving or being removed, or the trip being edited or archived
# (all of which take FOR UPDATE on trips), cannot race with an expense change,
# while concurrent expenses on the same trip do not block each other.
LOCK_TRIP = """
SELECT trip_id, status, start_date, end_date
FROM trips
WHERE trip_id = %(trip_id)s
FOR SHARE
"""

# Members of the trip for the payer / participant lists. A deactivated member
# is offered only if they are already part of the expense being edited.
MEMBERS = """
SELECT u.user_id, u.full_name, u.is_active
FROM trip_members m
JOIN users u ON u.user_id = m.user_id
WHERE m.trip_id = %(trip_id)s
  AND (u.is_active OR u.user_id = ANY(%(keep_ids)s::INTEGER[]))
ORDER BY u.full_name
"""

# Every member of the trip (including deactivated accounts) for the list filters.
ALL_MEMBERS = """
SELECT u.user_id, u.full_name, u.is_active
FROM trip_members m
JOIN users u ON u.user_id = m.user_id
WHERE m.trip_id = %(trip_id)s
ORDER BY u.full_name
"""

# Active categories, plus the current one of an expense that is being edited
# even if the admin has deactivated it in the meantime (FR-05).
CATEGORIES = """
SELECT category_id, name
FROM expense_categories
WHERE is_active OR category_id = %(keep_id)s
ORDER BY name
"""

# Active categories plus any deactivated one still used by this trip's expenses.
FILTER_CATEGORIES = """
SELECT c.category_id, c.name
FROM expense_categories c
WHERE c.is_active
   OR EXISTS (SELECT 1 FROM expenses e
              WHERE e.trip_id = %(trip_id)s AND e.category_id = c.category_id)
ORDER BY c.name
"""

CURRENCIES = """
SELECT currency_code, name
FROM currencies
ORDER BY currency_code = %(base)s DESC, currency_code
"""

# Activities of the trip an expense can optionally be linked to.
ACTIVITIES = """
SELECT activity_id, title, activity_date
FROM activities
WHERE trip_id = %(trip_id)s
ORDER BY activity_date, start_time NULLS FIRST, title
"""

# ---------------------------------------------------------------------------
# FR-18  List and filter the expenses of a trip
# A filter that is NULL is switched off. The participant filter uses EXISTS on
# expense_shares. COUNT(*) OVER () and SUM(...) OVER () give the number of
# matches and their total together with the rows of the page (LIMIT / OFFSET).
# ---------------------------------------------------------------------------
EXPENSE_LIST = """
SELECT e.expense_id, e.expense_date, e.description, e.split_method,
       c.name AS category, payer.full_name AS paid_by, e.paid_by AS paid_by_id,
       e.amount, e.currency_code,
       ROUND(e.amount * e.exchange_rate, 2) AS amount_in_base,
       e.reservation_id, a.title AS activity,
       my.share_amount AS my_share,
       (SELECT COUNT(*) FROM expense_shares s WHERE s.expense_id = e.expense_id) AS participants,
       COUNT(*) OVER ()                                     AS total_rows,
       SUM(ROUND(e.amount * e.exchange_rate, 2)) OVER ()    AS total_in_base
FROM expenses e
JOIN expense_categories c ON c.category_id = e.category_id
JOIN users payer          ON payer.user_id = e.paid_by
LEFT JOIN activities a    ON a.activity_id = e.activity_id
LEFT JOIN expense_shares my ON my.expense_id = e.expense_id AND my.user_id = %(user_id)s
WHERE e.trip_id = %(trip_id)s
  AND (%(category_id)s::INTEGER IS NULL OR e.category_id = %(category_id)s::INTEGER)
  AND (%(payer_id)s::INTEGER    IS NULL OR e.paid_by     = %(payer_id)s::INTEGER)
  AND (%(date_from)s::DATE      IS NULL OR e.expense_date >= %(date_from)s::DATE)
  AND (%(date_to)s::DATE        IS NULL OR e.expense_date <= %(date_to)s::DATE)
  AND (%(member_id)s::INTEGER IS NULL
       OR EXISTS (SELECT 1 FROM expense_shares s
                  WHERE s.expense_id = e.expense_id AND s.user_id = %(member_id)s::INTEGER))
ORDER BY e.expense_date DESC, e.expense_id DESC
LIMIT %(limit)s OFFSET %(offset)s
"""

# Is the logged-in user an organizer of the expense's trip (FR-19)?
_ORGANIZER = """EXISTS (SELECT 1 FROM trip_members o
               WHERE o.trip_id = e.trip_id AND o.user_id = %(user_id)s
                 AND o.member_role = 'organizer')"""

# One expense with its names; only members of its trip may see it.
EXPENSE_ONE = f"""
SELECT e.*, ROUND(e.amount * e.exchange_rate, 2) AS amount_in_base,
       t.name AS trip_name, t.status AS trip_status, t.base_currency,
       t.start_date, t.end_date,
       c.name AS category, payer.full_name AS paid_by_name,
       creator.full_name AS created_by_name, a.title AS activity,
       r.provider AS reservation_provider,
       (e.created_by = %(user_id)s OR {_ORGANIZER}) AS can_change
FROM expenses e
JOIN trips t              ON t.trip_id = e.trip_id
JOIN expense_categories c ON c.category_id = e.category_id
JOIN users payer          ON payer.user_id = e.paid_by
JOIN users creator        ON creator.user_id = e.created_by
LEFT JOIN activities a    ON a.activity_id = e.activity_id
LEFT JOIN reservations r  ON r.reservation_id = e.reservation_id
WHERE e.expense_id = %(expense_id)s
  AND EXISTS (SELECT 1 FROM trip_members m
              WHERE m.trip_id = e.trip_id AND m.user_id = %(user_id)s)
"""

# The shares of one expense with the percentage of the amount.
SHARES = """
SELECT s.user_id, u.full_name, s.share_amount,
       ROUND(s.share_amount * e.exchange_rate, 2)  AS share_in_base,
       ROUND(100 * s.share_amount / e.amount, 2)   AS percent
FROM expense_shares s
JOIN expenses e ON e.expense_id = s.expense_id
JOIN users u    ON u.user_id = s.user_id
WHERE s.expense_id = %(expense_id)s
ORDER BY u.full_name
"""

# ---------------------------------------------------------------------------
# FR-16  CREATE an expense
# INSERT ... SELECT writes the row only if the trip is active, the recorder
# and the payer are members, the payer's account is active and the category
# is active (a foreign key alone cannot check these). The rate to the trip's
# base currency is fixed now from the currencies table (NFR-10).
# ---------------------------------------------------------------------------
EXPENSE_INSERT = """
INSERT INTO expenses (trip_id, category_id, paid_by, created_by, activity_id,
                      description, amount, currency_code, exchange_rate,
                      expense_date, split_method)
SELECT t.trip_id, cat.category_id, %(paid_by)s, %(user_id)s, %(activity_id)s,
       %(description)s, %(amount)s, cur.currency_code,
       ROUND(cur.rate_to_try / base.rate_to_try, 6),
       %(expense_date)s, %(split_method)s
FROM trips t
JOIN currencies base          ON base.currency_code = t.base_currency
JOIN currencies cur           ON cur.currency_code  = %(currency_code)s
JOIN expense_categories cat   ON cat.category_id    = %(category_id)s AND cat.is_active
WHERE t.trip_id = %(trip_id)s AND t.status = 'active'
  AND %(expense_date)s::DATE BETWEEN t.start_date AND t.end_date
  AND EXISTS (SELECT 1 FROM trip_members m
              WHERE m.trip_id = t.trip_id AND m.user_id = %(user_id)s)
  AND EXISTS (SELECT 1 FROM trip_members m JOIN users u ON u.user_id = m.user_id
              WHERE m.trip_id = t.trip_id AND m.user_id = %(paid_by)s AND u.is_active)
  AND (%(activity_id)s::INTEGER IS NULL
       OR EXISTS (SELECT 1 FROM activities a
                  WHERE a.activity_id = %(activity_id)s AND a.trip_id = t.trip_id))
RETURNING expense_id, amount, currency_code, exchange_rate,
          ROUND(amount * exchange_rate, 2) AS amount_in_base
"""

# FR-17  The shares computed in Flask arrive as two parallel arrays. The join
# with trip_members drops anybody who is not a member of the trip, so the sum
# check below fails and the whole transaction is rolled back.
SHARES_INSERT = """
INSERT INTO expense_shares (expense_id, user_id, share_amount)
SELECT e.expense_id, x.user_id, x.share_amount
FROM expenses e
CROSS JOIN UNNEST(%(user_ids)s::INTEGER[], %(amounts)s::NUMERIC[]) AS x(user_id, share_amount)
JOIN trip_members m ON m.trip_id = e.trip_id AND m.user_id = x.user_id
WHERE e.expense_id = %(expense_id)s
"""

# NFR-04: run before COMMIT; Flask rolls back unless ok is TRUE.
SHARES_CHECK = """
SELECT e.amount, COALESCE(SUM(s.share_amount), 0) AS shares_total,
       e.amount = COALESCE(SUM(s.share_amount), 0) AS ok
FROM expenses e
LEFT JOIN expense_shares s ON s.expense_id = e.expense_id
WHERE e.expense_id = %(expense_id)s
GROUP BY e.amount
"""

# FR-16  Notify the participants; the recorder does not notify themselves.
NOTIFY_ADDED = """
INSERT INTO notifications (user_id, trip_id, notif_type, message)
SELECT s.user_id, e.trip_id, 'expense_added',
       LEFT(u.full_name || ' added "' || e.description || '" to "' || t.name
            || '" - your share is ' || s.share_amount || ' ' || e.currency_code, 255)
FROM expenses e
JOIN trips t          ON t.trip_id = e.trip_id
JOIN expense_shares s ON s.expense_id = e.expense_id
JOIN users u          ON u.user_id = %(user_id)s
WHERE e.expense_id = %(expense_id)s AND s.user_id <> %(user_id)s
"""

# ---------------------------------------------------------------------------
# FR-19  UPDATE / DELETE: only the creator or an organizer, only while the
# trip is active (archived trips are read-only). LOCK_FOR_CHANGE locks the
# expense row and returns the old participants, who are notified as well.
# ---------------------------------------------------------------------------
LOCK_FOR_CHANGE = f"""
SELECT e.expense_id, e.trip_id, e.description,
       ARRAY(SELECT s.user_id FROM expense_shares s
             WHERE s.expense_id = e.expense_id) AS old_participants
FROM expenses e
JOIN trips t ON t.trip_id = e.trip_id AND t.status = 'active'
WHERE e.expense_id = %(expense_id)s
  AND (e.created_by = %(user_id)s OR {_ORGANIZER})
FOR UPDATE OF e
"""

# The stored exchange rate is kept while the currency stays the same (NFR-10);
# a new currency gets today's rate. The payer must be an active member.
EXPENSE_UPDATE = """
UPDATE expenses e
SET category_id   = %(category_id)s,
    paid_by       = %(paid_by)s,
    activity_id   = %(activity_id)s,
    description   = %(description)s,
    amount        = %(amount)s,
    exchange_rate = CASE WHEN e.currency_code = cur.currency_code THEN e.exchange_rate
                         ELSE ROUND(cur.rate_to_try / base.rate_to_try, 6) END,
    currency_code = cur.currency_code,
    expense_date  = %(expense_date)s,
    split_method  = %(split_method)s,
    updated_at    = CURRENT_TIMESTAMP
FROM trips t
JOIN currencies base ON base.currency_code = t.base_currency
JOIN currencies cur  ON cur.currency_code  = %(currency_code)s
WHERE e.expense_id = %(expense_id)s
  AND t.trip_id = e.trip_id
  AND %(expense_date)s::DATE BETWEEN t.start_date AND t.end_date
  AND EXISTS (SELECT 1 FROM trip_members m JOIN users u ON u.user_id = m.user_id
              WHERE m.trip_id = e.trip_id AND m.user_id = %(paid_by)s
                AND (u.is_active OR u.user_id = e.paid_by))
  AND (%(activity_id)s::INTEGER IS NULL
       OR EXISTS (SELECT 1 FROM activities a
                  WHERE a.activity_id = %(activity_id)s AND a.trip_id = e.trip_id))
RETURNING e.expense_id, e.amount, e.currency_code
"""

# The old shares are replaced by the new split (then SHARES_INSERT + SHARES_CHECK).
SHARES_DELETE = """
DELETE FROM expense_shares WHERE expense_id = %(expense_id)s
"""

# Notify everybody affected by a change: the old and the new participants.
NOTIFY_CHANGED = """
INSERT INTO notifications (user_id, trip_id, notif_type, message)
SELECT x.user_id, e.trip_id, 'expense_changed',
       LEFT(u.full_name || ' changed "' || e.description || '" in "' || t.name
            || '"' || COALESCE(' - your share is now ' || s.share_amount || ' ' || e.currency_code,
                               ' - you are no longer part of it'), 255)
FROM expenses e
JOIN trips t ON t.trip_id = e.trip_id
JOIN users u ON u.user_id = %(user_id)s
JOIN (SELECT UNNEST(%(old_participants)s::INTEGER[]) AS user_id
      UNION
      SELECT s2.user_id FROM expense_shares s2 WHERE s2.expense_id = %(expense_id)s) x
  ON x.user_id <> %(user_id)s
LEFT JOIN expense_shares s ON s.expense_id = e.expense_id AND s.user_id = x.user_id
WHERE e.expense_id = %(expense_id)s
"""

# DELETE and notify the participants in one statement. The CTE still sees the
# shares, which are then removed by ON DELETE CASCADE.
EXPENSE_DELETE = f"""
WITH deleted AS (
    DELETE FROM expenses e
    USING trips t
    WHERE e.expense_id = %(expense_id)s
      AND t.trip_id = e.trip_id AND t.status = 'active'
      AND (e.created_by = %(user_id)s OR {_ORGANIZER})
    RETURNING e.expense_id, e.trip_id, e.description, t.name AS trip_name
), notified AS (
    INSERT INTO notifications (user_id, trip_id, notif_type, message)
    SELECT s.user_id, d.trip_id, 'expense_changed',
           LEFT(u.full_name || ' deleted "' || d.description || '" from "'
                || d.trip_name || '"', 255)
    FROM deleted d
    JOIN expense_shares s ON s.expense_id = d.expense_id
    JOIN users u          ON u.user_id = %(user_id)s
    WHERE s.user_id <> %(user_id)s
    RETURNING 1
)
SELECT d.expense_id, d.trip_id, d.description,
       (SELECT COUNT(*) FROM notified) AS notified
FROM deleted d
"""

# ---------------------------------------------------------------------------
# Q-03  Spending per category with share of the trip total (FR-20)
# JOIN + SUM / COUNT with GROUP BY; the window function SUM() OVER () adds up
# the category totals to the trip total for the percentage.
# ---------------------------------------------------------------------------
Q03_BY_CATEGORY = """
SELECT c.name                                       AS category,
       COUNT(*)                                     AS expense_count,
       SUM(ROUND(e.amount * e.exchange_rate, 2))    AS total,
       ROUND(100 * SUM(e.amount * e.exchange_rate)
                 / SUM(SUM(e.amount * e.exchange_rate)) OVER (), 1) AS percent_of_trip
FROM expenses e
JOIN expense_categories c ON c.category_id = e.category_id
WHERE e.trip_id = %(trip_id)s
GROUP BY c.category_id, c.name
ORDER BY total DESC
"""

# ---------------------------------------------------------------------------
# Q-04  Daily spending with running total (FR-20)
# GROUP BY expense_date, running total with SUM() OVER (ORDER BY date), and a
# correlated subquery counting the members who shared a cost that day.
# ---------------------------------------------------------------------------
Q04_BY_DAY = """
SELECT e.expense_date,
       COUNT(*)                                     AS expense_count,
       SUM(ROUND(e.amount * e.exchange_rate, 2))    AS day_total,
       SUM(SUM(ROUND(e.amount * e.exchange_rate, 2)))
           OVER (ORDER BY e.expense_date)           AS running_total,
       (SELECT COUNT(DISTINCT s.user_id)
        FROM expenses e2
        JOIN expense_shares s ON s.expense_id = e2.expense_id
        WHERE e2.trip_id = e.trip_id
          AND e2.expense_date = e.expense_date)     AS members_involved
FROM expenses e
WHERE e.trip_id = %(trip_id)s
GROUP BY e.trip_id, e.expense_date
ORDER BY e.expense_date
"""

# My spending per category (FR-20): the member's own shares (what they
# consumed, not what they paid) next to the average share per trip member.
# Conditional aggregation with FILTER and a scalar subquery for the member count.
MY_BY_CATEGORY = """
SELECT c.name AS category,
       COALESCE(SUM(ROUND(s.share_amount * e.exchange_rate, 2))
                    FILTER (WHERE s.user_id = %(user_id)s), 0)  AS my_share,
       ROUND(SUM(s.share_amount * e.exchange_rate)
             / (SELECT COUNT(*) FROM trip_members m WHERE m.trip_id = e.trip_id), 2)
                                                                 AS average_per_member
FROM expenses e
JOIN expense_shares s     ON s.expense_id = e.expense_id
JOIN expense_categories c ON c.category_id = e.category_id
WHERE e.trip_id = %(trip_id)s
GROUP BY e.trip_id, c.category_id, c.name
ORDER BY my_share DESC, c.name
"""

# Totals for the report header: trip total, what I paid and my share.
REPORT_TOTALS = """
SELECT COUNT(*)                                                    AS expense_count,
       COALESCE(SUM(ROUND(e.amount * e.exchange_rate, 2)), 0)      AS trip_total,
       COALESCE(SUM(ROUND(e.amount * e.exchange_rate, 2))
                FILTER (WHERE e.paid_by = %(user_id)s), 0)         AS i_paid,
       COALESCE((SELECT SUM(ROUND(s.share_amount * e2.exchange_rate, 2))
                 FROM expense_shares s JOIN expenses e2 ON e2.expense_id = s.expense_id
                 WHERE e2.trip_id = %(trip_id)s AND s.user_id = %(user_id)s), 0) AS my_share
FROM expenses e
WHERE e.trip_id = %(trip_id)s
"""
