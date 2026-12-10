"""Raw SQL of the admin panel (owner: Kıvanç Yavuz, FR-04, FR-05, Q-10, Q-11).

Same statements as sql/crud/01_kivanc_users_and_reference_crud.sql and
sql/queries/01_kivanc_queries.sql, with psycopg2 placeholders (NFR-03).
Table and column names cannot be placeholders, so the reference tables of
FR-05 have one fixed statement each (LOOKUPS below); nothing typed by the
user ever becomes part of the SQL text.
"""

# ---------------------------------------------------------------------------
# FR-04  Statistics page
# ---------------------------------------------------------------------------
OVERVIEW = """
SELECT (SELECT COUNT(*) FROM users WHERE is_active)                               AS active_users,
       (SELECT COUNT(*) FROM users WHERE NOT is_active)                           AS deactivated_users,
       (SELECT COUNT(*) FROM users WHERE system_role = 'admin' AND is_active)     AS admins,
       (SELECT COUNT(*) FROM trips WHERE status = 'active'
                                     AND start_date > CURRENT_DATE)               AS upcoming_trips,
       (SELECT COUNT(*) FROM trips WHERE status = 'active'
                                     AND CURRENT_DATE BETWEEN start_date AND end_date) AS ongoing_trips,
       (SELECT COUNT(*) FROM trips WHERE status = 'active'
                                     AND end_date < CURRENT_DATE)                 AS past_trips,
       (SELECT COUNT(*) FROM trips WHERE status = 'archived')                     AS archived_trips,
       (SELECT COUNT(*) FROM expenses)                                            AS expenses
"""

# Q-10  Monthly expense statistics in the system reference currency TRY.
# Derived table: expenses grouped by month, each amount converted with the
# currency's rate_to_try. Correlated subquery: the most used category of the month.
MONTHLY_STATS = """
SELECT m.month, m.expense_count, m.total_try,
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
ORDER BY m.month
"""

TOP_CATEGORIES = """
SELECT c.name, COUNT(e.expense_id) AS times_used
FROM expense_categories c
LEFT JOIN expenses e ON e.category_id = c.category_id
GROUP BY c.category_id, c.name
ORDER BY times_used DESC, c.name
LIMIT 5
"""

TOP_ACTIVITY_TYPES = """
SELECT t.name, COUNT(a.activity_id) AS times_used
FROM activity_types t
LEFT JOIN activities a ON a.activity_type_id = t.activity_type_id
GROUP BY t.activity_type_id, t.name
ORDER BY times_used DESC, t.name
LIMIT 5
"""

# Q-11  Active users without any trip or pending invitation.
UNUSED_ACCOUNTS = """
SELECT u.user_id, u.full_name, u.email, u.created_at::date AS registered_on
FROM users u
WHERE u.is_active
  AND NOT EXISTS (SELECT 1 FROM trip_members tm WHERE tm.user_id = u.user_id)
  AND NOT EXISTS (SELECT 1 FROM trip_invitations ti
                  WHERE ti.invited_user_id = u.user_id AND ti.status = 'pending')
ORDER BY u.created_at
"""

# ---------------------------------------------------------------------------
# FR-04  Users: search, role, deactivate / reactivate, delete
# ---------------------------------------------------------------------------
# Search by name or e-mail (ILIKE), filter by role and status, 20 per page.
# COUNT(*) OVER () returns the number of matches together with the page.
USER_SEARCH = """
SELECT u.user_id, u.full_name, u.email, u.system_role, u.is_active,
       u.created_at::date AS registered_on, u.deactivated_at,
       (SELECT COUNT(*) FROM trip_members m WHERE m.user_id = u.user_id) AS trips,
       COUNT(*) OVER () AS total
FROM users u
WHERE (%(q)s = '' OR u.full_name ILIKE %(pattern)s OR u.email ILIKE %(pattern)s)
  AND (%(role)s = '' OR u.system_role = %(role)s)
  AND (%(status)s = '' OR u.is_active = (%(status)s = 'active'))
ORDER BY u.user_id
LIMIT %(limit)s OFFSET %(offset)s
"""

USER_ONE = """
SELECT u.user_id, u.full_name, u.email, u.phone, u.preferred_currency, u.system_role,
       u.is_active, u.created_at, u.deactivated_at,
       (SELECT COUNT(*) FROM expenses e WHERE e.paid_by = u.user_id)    AS expenses_paid,
       (SELECT COUNT(*) FROM payments p
        WHERE p.payer_id = u.user_id OR p.receiver_id = u.user_id)      AS payments,
       (SELECT COUNT(*) FROM notifications n WHERE n.user_id = u.user_id) AS notifications
FROM users u
WHERE u.user_id = %(user_id)s
"""

USER_TRIPS = """
SELECT t.trip_id, t.name, t.status, t.start_date, t.end_date, m.member_role,
       (SELECT COUNT(*) FROM trip_members o
        WHERE o.trip_id = t.trip_id AND o.member_role = 'organizer') AS organizers
FROM trip_members m
JOIN trips t ON t.trip_id = m.trip_id
WHERE m.user_id = %(user_id)s
ORDER BY t.start_date DESC
"""

LOCK_USER = "SELECT user_id, is_active, system_role FROM users WHERE user_id = %(user_id)s FOR UPDATE"

ROLE_UPDATE = """
UPDATE users SET system_role = %(role)s
WHERE user_id = %(user_id)s AND system_role <> %(role)s
RETURNING full_name, system_role
"""

ADMIN_DEACTIVATE = """
UPDATE users SET is_active = FALSE, deactivated_at = CURRENT_TIMESTAMP
WHERE user_id = %(user_id)s AND is_active
RETURNING full_name
"""

REACTIVATE = """
UPDATE users SET is_active = TRUE, deactivated_at = NULL
WHERE user_id = %(user_id)s AND NOT is_active
RETURNING full_name
"""

CANCEL_PENDING_INVITATIONS = """
UPDATE trip_invitations
SET status = 'cancelled', responded_at = CURRENT_TIMESTAMP
WHERE invited_user_id = %(user_id)s AND status = 'pending'
"""

# Trips where the user is the only organizer among active accounts. They are
# locked (FOR UPDATE) so no role change can run between this check and the promotion.
SOLE_ORGANIZED_TRIPS = """
SELECT t.trip_id, t.name
FROM trip_members m
JOIN trips t ON t.trip_id = m.trip_id
WHERE m.user_id = %(user_id)s AND m.member_role = 'organizer'
  AND NOT EXISTS (SELECT 1 FROM trip_members o
                  JOIN users ou ON ou.user_id = o.user_id AND ou.is_active
                  WHERE o.trip_id = m.trip_id AND o.user_id <> m.user_id
                    AND o.member_role = 'organizer')
ORDER BY t.trip_id
FOR UPDATE OF t
"""

# FR-04: the member who joined the trip earliest (among active accounts) becomes
# organizer, so no trip is left without one. Ties are broken by user_id.
PROMOTE_EARLIEST = """
UPDATE trip_members m
SET member_role = 'organizer'
FROM users u
WHERE m.trip_id = %(trip_id)s AND u.user_id = m.user_id
  AND m.user_id = (SELECT o.user_id
                   FROM trip_members o
                   JOIN users ou ON ou.user_id = o.user_id AND ou.is_active
                   WHERE o.trip_id = %(trip_id)s AND o.user_id <> %(user_id)s
                   ORDER BY o.joined_at, o.user_id
                   LIMIT 1)
RETURNING m.user_id, u.full_name
"""

# Every foreign key to users is NO ACTION (except notifications, CASCADE), so the
# database itself refuses to delete an account that still has trip data.
USER_DELETE = "DELETE FROM users WHERE user_id = %(user_id)s RETURNING full_name, email"

# ---------------------------------------------------------------------------
# FR-05  Currencies
# ---------------------------------------------------------------------------
CURRENCY_LIST = """
SELECT c.currency_code, c.name, c.symbol, c.rate_to_try, c.updated_at,
         (SELECT COUNT(*) FROM users u        WHERE u.preferred_currency = c.currency_code)
       + (SELECT COUNT(*) FROM trips t        WHERE t.base_currency = c.currency_code)
       + (SELECT COUNT(*) FROM reservations r WHERE r.currency_code = c.currency_code)
       + (SELECT COUNT(*) FROM expenses e     WHERE e.currency_code = c.currency_code)
       + (SELECT COUNT(*) FROM payments p     WHERE p.currency_code = c.currency_code) AS times_used
FROM currencies c
ORDER BY c.currency_code = 'TRY' DESC, c.currency_code
"""

CURRENCY_ONE = """
SELECT currency_code, name, symbol, rate_to_try, updated_at
FROM currencies WHERE currency_code = %(code)s
"""

CURRENCY_INSERT = """
INSERT INTO currencies (currency_code, name, symbol, rate_to_try)
VALUES (%(code)s, %(name)s, %(symbol)s, %(rate)s)
RETURNING currency_code
"""

# The code is the primary key and is referenced by five tables, so it is not
# editable; the rate change records when it happened (updated_at).
CURRENCY_UPDATE = """
UPDATE currencies
SET name = %(name)s, symbol = %(symbol)s, rate_to_try = %(rate)s,
    updated_at = CASE WHEN rate_to_try <> %(rate)s THEN CURRENT_TIMESTAMP ELSE updated_at END
WHERE currency_code = %(code)s
RETURNING currency_code
"""

CURRENCY_DELETE = "DELETE FROM currencies WHERE currency_code = %(code)s RETURNING name"

# ---------------------------------------------------------------------------
# FR-05  Expense categories and activity types (same structure, fixed SQL per table)
# ---------------------------------------------------------------------------
def _lookup(table, key, used_in, used_col):
    return {
        "list": f"""
            SELECT x.{key} AS id, x.name, x.description, x.is_active,
                   (SELECT COUNT(*) FROM {used_in} u WHERE u.{used_col} = x.{key}) AS times_used
            FROM {table} x
            ORDER BY x.is_active DESC, x.name""",
        "one": f"SELECT {key} AS id, name, description, is_active FROM {table} WHERE {key} = %(id)s",
        "insert": f"INSERT INTO {table} (name, description) VALUES (%(name)s, %(description)s) "
                  f"RETURNING {key} AS id",
        "update": f"UPDATE {table} SET name = %(name)s, description = %(description)s "
                  f"WHERE {key} = %(id)s RETURNING {key} AS id",
        "set_active": f"UPDATE {table} SET is_active = %(active)s "
                      f"WHERE {key} = %(id)s RETURNING name",
        # A used value is refused by the foreign key (NO ACTION); the route then
        # deactivates it instead, as planned in Milestone 2.
        "delete": f"DELETE FROM {table} WHERE {key} = %(id)s RETURNING name",
    }


LOOKUPS = {
    "categories": dict(title="Expense categories", singular="expense category",
                       used_by="expenses",
                       sql=_lookup("expense_categories", "category_id", "expenses", "category_id")),
    "activity-types": dict(title="Activity types", singular="activity type",
                           used_by="activities",
                           sql=_lookup("activity_types", "activity_type_id", "activities",
                                       "activity_type_id")),
}
