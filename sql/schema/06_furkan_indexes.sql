-- Team Dynamix - indexes for NFR-06 (Furkan Ozkan)
--
-- NFR-06: with the demo data the trip dashboard, itinerary and expense list
-- load in under 2 seconds, and foreign-key and frequently filtered columns are
-- indexed. PostgreSQL indexes primary keys and UNIQUE columns by itself, but
-- not foreign keys, so every foreign key that is not the leading column of
-- such an index gets one here. Without them each ON DELETE CASCADE / SET NULL
-- and each "rows of this trip / of this user" lookup reads the whole table.
--
-- Where a list is filtered by one column and sorted by another, the index
-- holds both, so the rows come out of the index already in order. The test
-- "every foreign key is indexed" in sql/tests/03_furkan_constraint_tests.sql
-- checks that no foreign key is left without an index.

-- Lists of a trip, in the order the pages show them -------------------------
CREATE INDEX idx_activities_trip_day      ON activities (trip_id, activity_date, start_time);
CREATE INDEX idx_reservations_trip_start  ON reservations (trip_id, start_datetime);
CREATE INDEX idx_expenses_trip_date       ON expenses (trip_id, expense_date);
CREATE INDEX idx_payments_trip_date       ON payments (trip_id, payment_date);
CREATE INDEX idx_notifications_user_time  ON notifications (user_id, created_at DESC);

-- "Everything of this user": trips, answers, shares, payments -----------------
CREATE INDEX idx_trip_members_user          ON trip_members (user_id);
CREATE INDEX idx_activity_participants_user ON activity_participants (user_id);
CREATE INDEX idx_expense_shares_user        ON expense_shares (user_id);
CREATE INDEX idx_expenses_paid_by           ON expenses (paid_by);
CREATE INDEX idx_payments_payer             ON payments (payer_id);
CREATE INDEX idx_payments_receiver          ON payments (receiver_id);
CREATE INDEX idx_trip_invitations_invitee   ON trip_invitations (invited_user_id);

-- Links between activities, reservations and expenses (CASCADE / SET NULL) ---
-- (activity_id, trip_id) serves both the reservations of one activity and the
-- composite link reservations (trip_id, activity_id) -> activities.
CREATE INDEX idx_reservations_activity    ON reservations (activity_id, trip_id);
CREATE INDEX idx_expenses_activity        ON expenses (activity_id);
CREATE INDEX idx_notifications_trip       ON notifications (trip_id);

-- Remaining foreign keys: creators and lookup tables -------------------------
-- Used when a user, an activity type, a category or a currency is deleted or
-- deactivated, to find the rows that still refer to it.
CREATE INDEX idx_trips_created_by             ON trips (created_by);
CREATE INDEX idx_trips_base_currency          ON trips (base_currency);
CREATE INDEX idx_trip_invitations_invited_by  ON trip_invitations (invited_by);
CREATE INDEX idx_activities_type              ON activities (activity_type_id);
CREATE INDEX idx_activities_created_by        ON activities (created_by);
CREATE INDEX idx_reservations_created_by      ON reservations (created_by);
CREATE INDEX idx_reservations_currency        ON reservations (currency_code);
CREATE INDEX idx_expenses_category            ON expenses (category_id);
CREATE INDEX idx_expenses_created_by          ON expenses (created_by);
CREATE INDEX idx_expenses_currency            ON expenses (currency_code);
CREATE INDEX idx_payments_currency            ON payments (currency_code);
CREATE INDEX idx_users_preferred_currency     ON users (preferred_currency);
