-- Team Dynamix - BBF 302E
-- Owner: Kıvanç Yavuz
-- Raw SQL CRUD operations for: users, currencies, expense_categories, activity_types
-- (FR-01 - FR-05)
--
-- Demo: psql -U postgres -d team_dynamix -f sql/crud/01_kivanc_users_and_reference_crud.sql
-- Everything runs inside one transaction that is ROLLED BACK at the end,
-- so the demo can be repeated and leaves the sample data unchanged.
--
-- In Flask the same statements are sent with psycopg2 placeholders, e.g.
--   cur.execute("INSERT INTO users (full_name, email, password_hash) VALUES (%s, %s, %s) RETURNING user_id", (...))
-- All of them run this way in Flask: app/auth/routes.py (register, login),
-- app/account/sql.py (profile, password, deactivation) and app/admin/sql.py (admin panel).

\set ON_ERROR_STOP on
\pset footer off

BEGIN;

-- =====================================================================
-- users (FR-01 - FR-04)
-- =====================================================================

-- CREATE (FR-01): a guest registers. The password is stored only as a
-- Werkzeug scrypt hash (NFR-01); the new account gets the 'user' role by default.
INSERT INTO users (full_name, email, password_hash)
VALUES ('Test Traveller', 'test.traveller@example.com',
        'scrypt:32768:8:1$Xe7jgoTyJ8Bp1hfS$6a353bc8353652b7cf7f7802f124c6361686e22eaa42262bcf35edba255351a5b856214fac14671a4e2f77a94cadbaf8da499bae5306b424e65054354356f71d')
RETURNING user_id \gset new_
\echo 'CREATE user ->' :new_user_id

-- READ (FR-02): login looks the user up by e-mail. Flask then checks the
-- hash with check_password_hash and refuses deactivated accounts.
SELECT user_id, full_name, system_role, is_active
FROM users
WHERE email = 'test.traveller@example.com';

-- READ (FR-04): the admin searches users by name or e-mail.
SELECT user_id, full_name, email, system_role, is_active
FROM users
WHERE full_name ILIKE '%traveller%' OR email ILIKE '%traveller%'
ORDER BY full_name
LIMIT 10;

-- UPDATE (FR-03): the user edits the profile and preferred currency.
UPDATE users
SET full_name = 'Test Traveller Updated', phone = '+90 532 111 22 33', preferred_currency = 'EUR'
WHERE user_id = :new_user_id
RETURNING user_id, full_name, phone, preferred_currency;

-- UPDATE (FR-04): the admin changes the system role.
UPDATE users SET system_role = 'admin'
WHERE user_id = :new_user_id
RETURNING user_id, system_role;

-- UPDATE (FR-03 / FR-04): soft delete. The account is deactivated, not removed,
-- so the user's past records stay valid. The CHECK constraint requires
-- deactivated_at whenever is_active is FALSE.
UPDATE users SET is_active = FALSE, deactivated_at = CURRENT_TIMESTAMP
WHERE user_id = :new_user_id
RETURNING user_id, is_active, deactivated_at;

-- UPDATE (FR-04): the admin reactivates the account.
UPDATE users SET is_active = TRUE, deactivated_at = NULL
WHERE user_id = :new_user_id
RETURNING user_id, is_active;

-- DELETE (FR-04): the admin may delete only an account with no trip data.
-- Every foreign key to users uses NO ACTION, so the NOT EXISTS checks below
-- mirror what the database itself would refuse.
DELETE FROM users u
WHERE u.user_id = :new_user_id
  AND NOT EXISTS (SELECT 1 FROM trip_members tm WHERE tm.user_id = u.user_id)
  AND NOT EXISTS (SELECT 1 FROM trips t WHERE t.created_by = u.user_id)
  AND NOT EXISTS (SELECT 1 FROM expenses e WHERE e.paid_by = u.user_id OR e.created_by = u.user_id)
RETURNING user_id, email;

-- =====================================================================
-- currencies (FR-05)
-- =====================================================================

-- CREATE: the admin adds a currency.
INSERT INTO currencies (currency_code, name, symbol, rate_to_try)
VALUES ('AUD', 'Australian Dollar', 'A$', 33.2500)
RETURNING currency_code, name, rate_to_try;

-- READ: the currency list shown in forms and on the admin page.
SELECT currency_code, name, symbol, rate_to_try, updated_at
FROM currencies
ORDER BY currency_code;

-- UPDATE: the admin enters a new rate; updated_at records when.
UPDATE currencies SET rate_to_try = 33.4100, updated_at = CURRENT_TIMESTAMP
WHERE currency_code = 'AUD'
RETURNING currency_code, rate_to_try, updated_at;

-- DELETE: an unused currency can be deleted.
DELETE FROM currencies WHERE currency_code = 'AUD'
RETURNING currency_code;

-- =====================================================================
-- expense_categories and activity_types (FR-05)
-- =====================================================================

-- CREATE
INSERT INTO expense_categories (name, description)
VALUES ('Parking', 'Parking fees and tolls')
RETURNING category_id \gset new_
INSERT INTO activity_types (name, description)
VALUES ('Wine Tasting', 'Vineyard visits and tastings')
RETURNING activity_type_id \gset new_
\echo 'CREATE category ->' :new_category_id ', activity type ->' :new_activity_type_id

-- READ: active values offered in the add-expense / add-activity forms.
SELECT category_id, name FROM expense_categories WHERE is_active ORDER BY name;
SELECT activity_type_id, name FROM activity_types WHERE is_active ORDER BY name;

-- UPDATE: rename / describe.
UPDATE expense_categories SET description = 'Parking fees, tolls and car park tickets'
WHERE category_id = :new_category_id
RETURNING category_id, name, description;

-- DELETE or deactivate: a value that is not used anywhere is deleted;
-- a value that is already used is only deactivated (is_active = FALSE),
-- because the foreign keys would reject the delete.
-- 1) the new, unused category -> deleted
DELETE FROM expense_categories c
WHERE c.category_id = :new_category_id
  AND NOT EXISTS (SELECT 1 FROM expenses e WHERE e.category_id = c.category_id)
RETURNING category_id, name;

-- 2) the new, unused activity type -> deleted
DELETE FROM activity_types t
WHERE t.activity_type_id = :new_activity_type_id
  AND NOT EXISTS (SELECT 1 FROM activities a WHERE a.activity_type_id = t.activity_type_id)
RETURNING activity_type_id, name;

-- 3) 'Museum' is used by activities once that data is loaded -> deactivated instead
UPDATE activity_types t SET is_active = FALSE
WHERE t.name = 'Museum'
  AND EXISTS (SELECT 1 FROM activities a WHERE a.activity_type_id = t.activity_type_id)
RETURNING activity_type_id, name, is_active;

ROLLBACK;
\echo 'Demo finished - all changes rolled back.'
