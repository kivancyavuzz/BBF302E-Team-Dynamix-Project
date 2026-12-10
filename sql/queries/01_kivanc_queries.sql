-- Team Dynamix - BBF 302E
-- Owner: Kıvanç Yavuz
-- Complex queries planned in Milestone 2 (Section 9): Q-10, Q-11
-- plus the overview numbers of the admin statistics page (FR-04).
--
-- Run: psql -U postgres -d team_dynamix -f sql/queries/01_kivanc_queries.sql
-- Q-10 and Q-11 also run through Flask on the /admin page (app/admin/sql.py).

\set ON_ERROR_STOP on
\pset footer off

-- ---------------------------------------------------------------------
-- Q-10  Admin monthly statistics (FR-04)
-- Derived table: expenses grouped by month, every amount converted to the
-- system reference currency TRY with the currency's rate_to_try.
-- Correlated subquery: the most used expense category of that month.
-- Returns no rows until expense data is loaded.
-- ---------------------------------------------------------------------
\echo '\nQ-10 Monthly expense statistics in TRY'
SELECT m.month,
       m.expense_count,
       m.total_try,
       (SELECT ec.name
        FROM expenses e2
        JOIN expense_categories ec ON ec.category_id = e2.category_id
        WHERE date_trunc('month', e2.expense_date)::date = m.month
        GROUP BY ec.category_id, ec.name
        ORDER BY COUNT(*) DESC, ec.name
        LIMIT 1) AS top_category
FROM (
    SELECT date_trunc('month', e.expense_date)::date AS month,
           COUNT(*)                                  AS expense_count,
           ROUND(SUM(e.amount * c.rate_to_try), 2)   AS total_try
    FROM expenses e
    JOIN currencies c ON c.currency_code = e.currency_code
    GROUP BY date_trunc('month', e.expense_date)::date
) AS m
ORDER BY m.month;

-- ---------------------------------------------------------------------
-- Q-11  Active users without any trip or pending invitation (FR-04)
-- Two NOT EXISTS subqueries: the user is not a member of any trip and
-- has no invitation waiting for an answer. Helps the admin find unused accounts.
-- ---------------------------------------------------------------------
\echo '\nQ-11 Active users without any trip or pending invitation'
SELECT u.user_id, u.full_name, u.email, u.created_at::date AS registered_on
FROM users u
WHERE u.is_active
  AND NOT EXISTS (SELECT 1 FROM trip_members tm
                  WHERE tm.user_id = u.user_id)
  AND NOT EXISTS (SELECT 1 FROM trip_invitations ti
                  WHERE ti.invited_user_id = u.user_id AND ti.status = 'pending')
ORDER BY u.created_at;

-- ---------------------------------------------------------------------
-- Admin overview (FR-04): users by status, trips by phase, and the most
-- used expense categories and activity types.
-- ---------------------------------------------------------------------
\echo '\nAdmin overview: users and trips'
SELECT (SELECT COUNT(*) FROM users WHERE is_active)                            AS active_users,
       (SELECT COUNT(*) FROM users WHERE NOT is_active)                        AS deactivated_users,
       (SELECT COUNT(*) FROM trips WHERE status = 'active'
                                     AND start_date > CURRENT_DATE)            AS upcoming_trips,
       (SELECT COUNT(*) FROM trips WHERE status = 'active'
                                     AND CURRENT_DATE BETWEEN start_date AND end_date) AS ongoing_trips,
       (SELECT COUNT(*) FROM trips WHERE status = 'archived')                  AS archived_trips;

\echo '\nAdmin overview: most used activity types'
SELECT t.name, COUNT(a.activity_id) AS times_used
FROM activity_types t
LEFT JOIN activities a ON a.activity_type_id = t.activity_type_id
GROUP BY t.activity_type_id, t.name
ORDER BY times_used DESC, t.name
LIMIT 5;

\echo '\nAdmin overview: most used expense categories'
SELECT c.name, COUNT(e.expense_id) AS times_used
FROM expense_categories c
LEFT JOIN expenses e ON e.category_id = c.category_id
GROUP BY c.category_id, c.name
ORDER BY times_used DESC, c.name
LIMIT 5;
