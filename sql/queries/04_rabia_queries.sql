-- Team Dynamix - BBF 302E
-- Owner: Rabia Yıldız
-- Complex queries planned in Milestone 2 (Section 9): Q-03, Q-04
-- plus the member's own spending per category shown on the report page (FR-20).
--
-- Run: psql -U postgres -d team_dynamix -f sql/queries/04_rabia_queries.sql
-- In Flask, :trip_id / :user_id become psycopg2 %s placeholders.
-- Every amount is converted to the trip base currency with the exchange
-- rate stored on the expense (NFR-10), so old reports never change.

\set ON_ERROR_STOP on
\pset footer off

-- Demo parameters: the trip with the most expenses, and its member with the most shares.
SELECT trip_id FROM expenses GROUP BY trip_id ORDER BY COUNT(*) DESC, trip_id LIMIT 1 \gset
SELECT s.user_id
FROM expense_shares s JOIN expenses e ON e.expense_id = s.expense_id
WHERE e.trip_id = :trip_id
GROUP BY s.user_id ORDER BY COUNT(*) DESC, s.user_id LIMIT 1 \gset
\echo 'trip_id =' :trip_id ', user_id =' :user_id

-- ---------------------------------------------------------------------
-- Q-03  Spending per category with share of the trip total (FR-20)
-- JOIN + SUM / COUNT with GROUP BY; the window function SUM() OVER ()
-- adds up the category totals to the trip total for the percentage.
-- ---------------------------------------------------------------------
\echo '\nQ-03 Spending per category'
SELECT c.name                                       AS category,
       COUNT(*)                                     AS expense_count,
       SUM(ROUND(e.amount * e.exchange_rate, 2))    AS total,
       t.base_currency                              AS currency,
       ROUND(100 * SUM(e.amount * e.exchange_rate)
                 / SUM(SUM(e.amount * e.exchange_rate)) OVER (), 1) AS percent_of_trip
FROM expenses e
JOIN expense_categories c ON c.category_id = e.category_id
JOIN trips t              ON t.trip_id = e.trip_id
WHERE e.trip_id = :trip_id
GROUP BY c.category_id, c.name, t.base_currency
ORDER BY total DESC;

-- ---------------------------------------------------------------------
-- Q-04  Daily spending with running total (FR-20)
-- GROUP BY expense_date, running total with SUM() OVER (ORDER BY date),
-- and a correlated subquery counting the members who shared a cost that day.
-- ---------------------------------------------------------------------
\echo '\nQ-04 Daily spending with running total'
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
WHERE e.trip_id = :trip_id
GROUP BY e.trip_id, e.expense_date
ORDER BY e.expense_date;

-- ---------------------------------------------------------------------
-- My spending per category (FR-20): the member's own shares (what they
-- consumed, not what they paid) next to the average share per trip member.
-- Conditional aggregation with FILTER and a scalar subquery for the member count.
-- ---------------------------------------------------------------------
\echo '\nMy spending per category compared with the trip average'
SELECT c.name AS category,
       COALESCE(SUM(ROUND(s.share_amount * e.exchange_rate, 2))
                    FILTER (WHERE s.user_id = :user_id), 0)  AS my_share,
       ROUND(SUM(s.share_amount * e.exchange_rate)
             / (SELECT COUNT(*) FROM trip_members m WHERE m.trip_id = e.trip_id), 2)
                                                             AS average_per_member
FROM expenses e
JOIN expense_shares s     ON s.expense_id = e.expense_id
JOIN expense_categories c ON c.category_id = e.category_id
WHERE e.trip_id = :trip_id
GROUP BY e.trip_id, c.category_id, c.name
ORDER BY my_share DESC, c.name;
