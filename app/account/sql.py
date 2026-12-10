"""Raw SQL of the account module (owner: Kıvanç Yavuz, FR-03).

Same statements as sql/crud/01_kivanc_users_and_reference_crud.sql, with
psycopg2 placeholders (%(name)s) instead of literal values (NFR-03).
"""

from ..trips.sql import BALANCE, SOLE_ORGANIZER_TRIPS  # noqa: F401  (Q-09 is shared)

PROFILE = """
SELECT u.user_id, u.full_name, u.email, u.phone, u.preferred_currency,
       c.name AS currency_name, u.system_role, u.created_at,
       (SELECT COUNT(*) FROM trip_members m WHERE m.user_id = u.user_id) AS trips,
       (SELECT COUNT(*) FROM trip_members m
        JOIN trips t ON t.trip_id = m.trip_id
        WHERE m.user_id = u.user_id AND m.member_role = 'organizer'
          AND t.status = 'active')                                        AS organizing
FROM users u
JOIN currencies c ON c.currency_code = u.preferred_currency
WHERE u.user_id = %(user_id)s
"""

CURRENCIES = "SELECT currency_code, name FROM currencies ORDER BY currency_code"

# UPDATE (FR-03): the user edits only their own row. The FK on
# preferred_currency rejects a currency code that does not exist.
PROFILE_UPDATE = """
UPDATE users
SET full_name = %(full_name)s, phone = %(phone)s, preferred_currency = %(preferred_currency)s
WHERE user_id = %(user_id)s AND is_active
RETURNING full_name
"""

PASSWORD_HASH = "SELECT password_hash FROM users WHERE user_id = %(user_id)s"

PASSWORD_UPDATE = """
UPDATE users SET password_hash = %(password_hash)s
WHERE user_id = %(user_id)s AND is_active
"""

# Deactivation checks (FR-03 a): trips where the user's balance is not zero.
# The balance is the same expression the trips module uses for leaving a trip:
# paid expenses - own shares + confirmed payments sent - confirmed payments received,
# in the trip's base currency.
OPEN_BALANCES = f"""
SELECT * FROM (
    SELECT t.trip_id, t.name, t.base_currency, t.status,
           ROUND({BALANCE.format(m='m')}, 2) AS balance
    FROM trip_members m
    JOIN trips t ON t.trip_id = m.trip_id
    WHERE m.user_id = %(user_id)s
) b
WHERE ABS(b.balance) >= 0.01
ORDER BY b.trip_id
"""

# Locks the user's row so two deactivation requests cannot run side by side.
LOCK_USER = "SELECT user_id, is_active FROM users WHERE user_id = %(user_id)s FOR UPDATE"

# Soft delete (FR-03): the row stays, so past expenses and payments keep their
# payer; the CHECK (is_active OR deactivated_at IS NOT NULL) needs the timestamp.
DEACTIVATE = """
UPDATE users
SET is_active = FALSE, deactivated_at = CURRENT_TIMESTAMP
WHERE user_id = %(user_id)s AND is_active
RETURNING deactivated_at
"""

# Invitations waiting for a deactivated user can never be answered: cancel them.
CANCEL_PENDING_INVITATIONS = """
UPDATE trip_invitations
SET status = 'cancelled', responded_at = CURRENT_TIMESTAMP
WHERE invited_user_id = %(user_id)s AND status = 'pending'
"""
