-- Team Dynamix - BBF 302E
-- Owner: Rabia Yıldız
-- Sample data for: expenses, expense_shares
--
-- Run AFTER the data of currencies, users, expense_categories (01),
-- trips, trip_destinations, trip_members (02) and
-- activities, activity_participants, reservations (03):
--   psql -U postgres -d team_dynamix -f sql/data/04_rabia_expenses.sql
--
-- The rows are generated from the data that already exists, so they are
-- always consistent with the rest of the database:
--   * payers and participants are always members of the same trip,
--   * every expense date lies inside its trip's dates and not after the data
--     date (trips starting within a month only have their prepaid hotel and
--     flight, later trips have no expenses yet),
--   * prices are defined in EUR and converted to the currency of the day's
--     destination country (or the trip base currency); exchange_rate keeps
--     the rate to the trip base currency at recording time (NFR-10),
--   * confirmed reservations are converted into an expense at most once (FR-15),
--   * the shares of every expense add up exactly to its amount (NFR-04).
--
-- Expenses come from three sources:
--   1) confirmed reservations (hotel, flight, transfer, tickets),
--   2) past activities with a cost, split between the members who went,
--   3) everyday costs of every past trip day (meals, taxis, souvenirs, ...).
-- The data is a snapshot of 2026-12-02 12:00, the same data date as 02 and 05;
-- nothing is recorded after that.

\set ON_ERROR_STOP on

-- Stop with a clear message if the tables this script depends on are empty.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM trip_members) OR NOT EXISTS (SELECT 1 FROM activities)
       OR (SELECT COUNT(*) FROM expense_categories
           WHERE name IN ('Food & Drinks', 'Accommodation', 'Transport', 'Activities & Tickets',
                          'Shopping', 'Nightlife', 'Health', 'Communication',
                          'Fees & Insurance')) < 9 THEN
        RAISE EXCEPTION 'Load the data files 01, 02 and 03 first.';
    END IF;
    IF EXISTS (SELECT 1 FROM expenses) THEN
        RAISE EXCEPTION 'expenses is not empty; rebuild with sql/schema.sql and load the data again.';
    END IF;
END $$;

BEGIN;

-- Repeatable pseudo-random number in [0, 1) from a text key, so every load
-- produces the same data. pg_temp: the function disappears with the session.
CREATE FUNCTION pg_temp.rnd(key TEXT) RETURNS NUMERIC
LANGUAGE SQL IMMUTABLE
AS $$ SELECT ('x' || SUBSTR(MD5(key), 1, 7))::BIT(28)::INTEGER / 268435456.0 $$;

CREATE TEMP TABLE params ON COMMIT DROP AS
SELECT TIMESTAMP '2026-12-02 12:00:00' AS now_ts, DATE '2026-12-02' AS today;

-- Members of every trip, numbered with the organizers first.
CREATE TEMP TABLE trip_member_list ON COMMIT DROP AS
SELECT m.trip_id, m.user_id,
       ROW_NUMBER() OVER (PARTITION BY m.trip_id
                          ORDER BY (m.member_role = 'organizer') DESC, m.user_id) AS member_no,
       COUNT(*)     OVER (PARTITION BY m.trip_id)                            AS member_count
FROM trip_members m;

-- Every trip day up to the data date, with the city of that day and its local currency,
-- and the next city on days when the group moves on to the next stop.
-- Countries whose currency is not in the currencies table use the base currency.
CREATE TEMP TABLE trip_day ON COMMIT DROP AS
WITH country_currency (country, currency_code) AS (
    VALUES ('austria', 'EUR'), ('belgium', 'EUR'), ('croatia', 'EUR'), ('finland', 'EUR'),
           ('france', 'EUR'), ('germany', 'EUR'), ('greece', 'EUR'), ('ireland', 'EUR'),
           ('italy', 'EUR'), ('netherlands', 'EUR'), ('portugal', 'EUR'), ('spain', 'EUR'),
           ('united kingdom', 'GBP'), ('england', 'GBP'), ('scotland', 'GBP'),
           ('switzerland', 'CHF'), ('japan', 'JPY'), ('sweden', 'SEK'), ('norway', 'NOK'),
           ('denmark', 'DKK'), ('canada', 'CAD'), ('united states', 'USD'), ('usa', 'USD'),
           ('türkiye', 'TRY'), ('turkey', 'TRY'), ('turkiye', 'TRY')
)
SELECT t.trip_id, d::date AS day, d::date - t.start_date AS day_no,
       t.base_currency,
       COALESCE(cur.currency_code, t.base_currency) AS local_currency,
       dest.city,
       next_stop.city AS next_city
FROM trips t
CROSS JOIN params p
CROSS JOIN LATERAL generate_series(t.start_date, LEAST(t.end_date, p.today),
                                   INTERVAL '1 day') AS d
LEFT JOIN LATERAL (
    SELECT x.city, x.country FROM trip_destinations x
    WHERE x.trip_id = t.trip_id AND d::date BETWEEN x.arrival_date AND x.departure_date
    ORDER BY x.stop_order LIMIT 1) dest ON TRUE
LEFT JOIN LATERAL (
    SELECT x.city FROM trip_destinations x
    WHERE x.trip_id = t.trip_id AND x.stop_order > 1 AND x.arrival_date = d::date
    ORDER BY x.stop_order LIMIT 1) next_stop ON TRUE
LEFT JOIN country_currency cc ON cc.country = LOWER(dest.country)
LEFT JOIN currencies cur      ON cur.currency_code = cc.currency_code
WHERE EXISTS (SELECT 1 FROM trip_members m WHERE m.trip_id = t.trip_id);  -- skip trips without members

-- One row per expense to insert; the shares are computed from participants.
CREATE TEMP TABLE planned_expense (
    plan_no         INTEGER GENERATED ALWAYS AS IDENTITY,
    trip_id         INTEGER,
    category_id     INTEGER,
    paid_by         INTEGER,
    created_by      INTEGER,
    activity_id     INTEGER,
    reservation_id  INTEGER,
    description     VARCHAR(200),
    amount          NUMERIC(12,2),
    currency_code   CHAR(3),
    exchange_rate   NUMERIC(14,6),
    expense_date    DATE,
    split_method    VARCHAR(10),
    participants    INTEGER[],
    recorded_at     TIMESTAMP,
    edited_at       TIMESTAMP,
    seed            TEXT
) ON COMMIT DROP;

-- ---------------------------------------------------------------------------
-- 1) Converted reservations (FR-15). Hotel and flight are paid and recorded
--    a month before the trip (not before the trip was created), other
--    confirmed bookings right after they took place. Bookings of later trips,
--    pending and cancelled ones stay unconverted (Q-07 lists them).
--    Split between all trip members; the hotel of every second trip by room
--    size (percentage), the rest equally.
-- ---------------------------------------------------------------------------
INSERT INTO planned_expense (trip_id, category_id, paid_by, created_by, activity_id,
                             reservation_id, description, amount, currency_code,
                             exchange_rate, expense_date, split_method, participants,
                             recorded_at, seed)
SELECT r.trip_id, c.category_id, r.created_by, r.created_by, r.activity_id,
       r.reservation_id,
       INITCAP(r.reservation_type) || ': ' || r.provider,
       r.cost, r.currency_code,
       ROUND(cur.rate_to_try / base.rate_to_try, 6),
       r.start_datetime::date,
       CASE WHEN r.reservation_type = 'accommodation' AND r.trip_id % 2 = 0
            THEN 'percentage' ELSE 'equal' END,
       ARRAY(SELECT l.user_id FROM trip_member_list l
             WHERE l.trip_id = r.trip_id ORDER BY l.member_no),
       rec.recorded_at,
       'res/' || r.reservation_id
FROM reservations r
CROSS JOIN params p
JOIN trips t         ON t.trip_id = r.trip_id
JOIN currencies cur  ON cur.currency_code = r.currency_code
JOIN currencies base ON base.currency_code = t.base_currency
JOIN expense_categories c
  ON c.name = CASE r.reservation_type
                  WHEN 'accommodation' THEN 'Accommodation'
                  WHEN 'flight'        THEN 'Transport'
                  WHEN 'transport'     THEN 'Transport'
                  WHEN 'restaurant'    THEN 'Food & Drinks'
                  ELSE 'Activities & Tickets' END
CROSS JOIN LATERAL (
    SELECT CASE WHEN r.reservation_type IN ('accommodation', 'flight')
                THEN GREATEST(r.start_datetime - INTERVAL '30 days',
                              t.created_at + INTERVAL '1 hour')
                ELSE COALESCE(r.end_datetime, r.start_datetime) + INTERVAL '1 hour'
           END AS recorded_at) rec
WHERE r.status = 'confirmed'
  AND r.cost > 0
  AND rec.recorded_at <= p.now_ts;

-- ---------------------------------------------------------------------------
-- 2) Past activities with an estimated cost, paid by the creator (or the first
--    member who went) and split between the members marked 'going'.
--    Activities whose ticket was already converted above are skipped.
-- ---------------------------------------------------------------------------
INSERT INTO planned_expense (trip_id, category_id, paid_by, created_by, activity_id,
                             reservation_id, description, amount, currency_code,
                             exchange_rate, expense_date, split_method, participants,
                             recorded_at, seed)
SELECT a.trip_id, c.category_id, payer.user_id, payer.user_id, a.activity_id, NULL,
       a.title,
       -- est. cost is in the base currency; the real bill differs by -10% .. +15%
       ROUND(a.est_cost_per_person * g.going_count
             * (0.90 + 0.25 * pg_temp.rnd('act/' || a.activity_id))
             * base.rate_to_try / cur.rate_to_try, 2),
       cur.currency_code,
       ROUND(cur.rate_to_try / base.rate_to_try, 6),
       a.activity_date,
       CASE WHEN ty.name IN ('Dinner', 'Shopping') THEN 'exact' ELSE 'equal' END,
       g.going,
       a.activity_date + COALESCE(a.end_time, a.start_time, TIME '12:00'),
       'act/' || a.activity_id
FROM activities a
CROSS JOIN params p
JOIN trip_day td      ON td.trip_id = a.trip_id AND td.day = a.activity_date
JOIN activity_types ty ON ty.activity_type_id = a.activity_type_id
JOIN currencies cur   ON cur.currency_code = td.local_currency
JOIN currencies base  ON base.currency_code = td.base_currency
JOIN expense_categories c
  ON c.name = CASE WHEN ty.name = 'Dinner'                  THEN 'Food & Drinks'
                   WHEN ty.name = 'Shopping'                THEN 'Shopping'
                   WHEN ty.name IN ('Nightlife', 'Concert') THEN 'Nightlife'
                   ELSE 'Activities & Tickets' END
CROSS JOIN LATERAL (
    SELECT ARRAY_AGG(ap.user_id ORDER BY ap.user_id) AS going, COUNT(*) AS going_count
    FROM activity_participants ap
    WHERE ap.activity_id = a.activity_id AND ap.status = 'going') g
CROSS JOIN LATERAL (
    SELECT CASE WHEN a.created_by = ANY (g.going) THEN a.created_by
                ELSE g.going[1] END AS user_id) payer
WHERE a.est_cost_per_person > 0
  AND g.going_count > 0
  AND a.activity_date + COALESCE(a.end_time, a.start_time, TIME '12:00') <= p.now_ts
  AND NOT EXISTS (SELECT 1 FROM reservations r
                  WHERE r.activity_id = a.activity_id
                    AND r.status <> 'cancelled' AND r.cost > 0);

-- ---------------------------------------------------------------------------
-- 3) Everyday costs of every trip day that has already passed. The catalogue
--    gives a price range in EUR (per person or for the whole bill), how often
--    the cost occurs and how likely each member is to join. The payer is a
--    member chosen at random, organizers more often, so balances differ.
--    days: every day, the first day, every third day, the day the group
--    moves on to the next stop, or days without a dinner activity.
-- ---------------------------------------------------------------------------
WITH catalog (item, category, at_time, eur_low, eur_high, per_person, split_method,
              join_chance, day_chance, days, in_base) AS (
    VALUES
    ('Travel insurance',            'Fees & Insurance',     TIME '08:00', 12, 25, TRUE,  'equal',      1.00, 1.00, 'first',     TRUE),
    ('Local SIM cards',             'Communication',        TIME '08:30', 10, 20, TRUE,  'equal',      1.00, 1.00, 'first',     FALSE),
    ('Breakfast and coffee',        'Food & Drinks',        TIME '09:00',  4,  9, TRUE,  'equal',      0.60, 1.00, 'every',     FALSE),
    ('Train or bus to',             'Transport',            TIME '09:30', 15, 45, TRUE,  'equal',      1.00, 1.00, 'new_stop',  FALSE),
    ('Public transport tickets',    'Transport',            TIME '10:15',  2,  4, TRUE,  'equal',      0.90, 0.85, 'every',     FALSE),
    ('Pharmacy',                    'Health',               TIME '11:00',  6, 25, FALSE, 'equal',      0.25, 0.08, 'every',     FALSE),
    ('Sightseeing tickets',         'Activities & Tickets', TIME '11:30',  8, 22, TRUE,  'equal',      0.70, 0.45, 'every',     FALSE),
    ('Fuel and parking',            'Transport',            TIME '12:00', 20, 50, FALSE, 'percentage', 0.70, 0.25, 'every',     FALSE),
    ('Lunch',                       'Food & Drinks',        TIME '13:30', 12, 24, TRUE,  'exact',      0.80, 1.00, 'every',     FALSE),
    ('Bike or scooter rental',      'Transport',            TIME '14:30',  6, 15, TRUE,  'equal',      0.50, 0.20, 'every',     FALSE),
    ('Coffee and dessert',          'Food & Drinks',        TIME '15:30',  3,  8, TRUE,  'equal',      0.60, 0.65, 'every',     FALSE),
    ('Snacks and water',            'Food & Drinks',        TIME '16:00',  2,  6, TRUE,  'equal',      0.50, 0.85, 'every',     FALSE),
    ('Souvenirs',                   'Shopping',             TIME '17:00',  8, 40, FALSE, 'exact',      0.40, 0.45, 'every',     FALSE),
    ('Taxi ride',                   'Transport',            TIME '18:30', 12, 35, FALSE, 'equal',      0.50, 0.60, 'every',     FALSE),
    ('Groceries for the apartment', 'Food & Drinks',        TIME '19:00', 30, 80, FALSE, 'equal',      1.00, 1.00, 'third',     FALSE),
    ('Dinner',                      'Food & Drinks',        TIME '20:00', 15, 32, TRUE,  'exact',      0.85, 0.95, 'no_dinner', FALSE),
    ('Drinks at a bar',             'Nightlife',            TIME '22:30',  7, 16, TRUE,  'exact',      0.60, 0.50, 'every',     FALSE),
    ('Late-night snack',            'Food & Drinks',        TIME '23:15',  4,  9, TRUE,  'equal',      0.40, 0.30, 'every',     FALSE)
),
candidate AS (
    SELECT td.*, c.*,
           'day/' || td.trip_id || '/' || td.day_no || '/' || c.item AS seed
    FROM trip_day td
    CROSS JOIN catalog c
    CROSS JOIN params p
    WHERE td.day + c.at_time <= p.now_ts
      AND CASE c.days
              WHEN 'first'     THEN td.day_no = 0
              WHEN 'third'     THEN td.day_no % 3 = 0
              WHEN 'new_stop'  THEN td.next_city IS NOT NULL
              WHEN 'no_dinner' THEN NOT EXISTS (
                  SELECT 1 FROM activities a
                  JOIN activity_types ty ON ty.activity_type_id = a.activity_type_id
                  WHERE a.trip_id = td.trip_id AND a.activity_date = td.day
                    AND ty.name = 'Dinner')
              ELSE TRUE END
),
chosen AS (
    SELECT x.*,
           (SELECT l.user_id FROM trip_member_list l
            WHERE l.trip_id = x.trip_id
              AND l.member_no = 1 + FLOOR(POWER(pg_temp.rnd(x.seed || '/payer'), 1.6)
                                          * l.member_count)) AS payer
    FROM candidate x
    WHERE pg_temp.rnd(x.seed) < x.day_chance
),
with_people AS (
    SELECT ch.*,
           ARRAY(SELECT l.user_id FROM trip_member_list l
                 WHERE l.trip_id = ch.trip_id
                   AND (l.user_id = ch.payer
                        OR pg_temp.rnd(ch.seed || '/' || l.user_id) < ch.join_chance)
                 ORDER BY l.member_no) AS participants
    FROM chosen ch
)
INSERT INTO planned_expense (trip_id, category_id, paid_by, created_by, activity_id,
                             reservation_id, description, amount, currency_code,
                             exchange_rate, expense_date, split_method, participants,
                             recorded_at, seed)
SELECT w.trip_id, c.category_id, w.payer, w.payer, NULL, NULL,
       CASE WHEN w.days = 'new_stop' THEN w.item || ' ' || w.next_city
            ELSE w.item || COALESCE(' – ' || w.city, '') END,
       ROUND((w.eur_low + (w.eur_high - w.eur_low) * pg_temp.rnd(w.seed || '/amount'))
             * CASE WHEN w.per_person THEN CARDINALITY(w.participants) ELSE 1 END
             * eur.rate_to_try / cur.rate_to_try, 2),
       cur.currency_code,
       ROUND(cur.rate_to_try / base.rate_to_try, 6),
       w.day, w.split_method, w.participants,
       LEAST(w.day + w.at_time + pg_temp.rnd(w.seed || '/time') * INTERVAL '45 minutes',
             p.now_ts),
       w.seed
FROM with_people w
CROSS JOIN params p
JOIN expense_categories c ON c.name = w.category
JOIN currencies cur       ON cur.currency_code = CASE WHEN w.in_base THEN w.base_currency
                                                      ELSE w.local_currency END
JOIN currencies base      ON base.currency_code = w.base_currency
CROSS JOIN (SELECT rate_to_try FROM currencies WHERE currency_code = 'EUR') eur;

-- About one in five everyday expenses is recorded by an organizer for the payer.
UPDATE planned_expense pe
SET created_by = l.user_id
FROM trip_member_list l
WHERE l.trip_id = pe.trip_id AND l.member_no = 1
  AND pe.activity_id IS NULL AND pe.reservation_id IS NULL
  AND pg_temp.rnd(pe.seed || '/recorded') < 0.2;

-- About one in ten expenses was edited later (FR-19).
UPDATE planned_expense pe
SET edited_at = LEAST(pe.recorded_at + pg_temp.rnd(pe.seed || '/edit2') * INTERVAL '2 days',
                      p.now_ts)
FROM params p
WHERE pg_temp.rnd(pe.seed || '/edit') < 0.1;

-- ---------------------------------------------------------------------------
-- 4) Insert every expense with its shares, the same way the Flask app does in
--    one transaction (FR-16, FR-17, NFR-04): INSERT the expense, INSERT one
--    share per participant, then check that the shares add up to the amount.
--      equal      - amount / n rounded down to the cent; the cents left over
--                   go to the first participants,
--      exact      - each participant's own part (weights 0.6 .. 1.4),
--      percentage - whole percentages from the same weights; only the
--                   resulting amounts are stored.
--    For exact and percentage the last participant takes the rounding rest.
-- ---------------------------------------------------------------------------
DO $$
DECLARE
    p           RECORD;
    new_id      INTEGER;
    n           INTEGER;
    shares_sum  NUMERIC(12,2);
BEGIN
    FOR p IN SELECT * FROM planned_expense
             ORDER BY trip_id, expense_date, recorded_at, plan_no
    LOOP
        INSERT INTO expenses (trip_id, category_id, paid_by, created_by, activity_id,
                              reservation_id, description, amount, currency_code,
                              exchange_rate, expense_date, split_method,
                              created_at, updated_at)
        VALUES (p.trip_id, p.category_id, p.paid_by, p.created_by, p.activity_id,
                p.reservation_id, p.description, p.amount, p.currency_code,
                p.exchange_rate, p.expense_date, p.split_method,
                p.recorded_at, COALESCE(p.edited_at, p.recorded_at))
        RETURNING expense_id INTO new_id;

        n := CARDINALITY(p.participants);

        INSERT INTO expense_shares (expense_id, user_id, share_amount)
        SELECT new_id, s.user_id,
               CASE WHEN p.split_method <> 'equal' AND s.pos = n
                    THEN p.amount - (SUM(s.share) OVER () - s.share)
                    ELSE s.share END
        FROM (
            SELECT u.user_id, u.pos,
                   CASE p.split_method
                       WHEN 'equal' THEN
                           (FLOOR(p.amount * 100 / n)
                            + CASE WHEN u.pos <= p.amount * 100 - FLOOR(p.amount * 100 / n) * n
                                   THEN 1 ELSE 0 END) / 100
                       WHEN 'exact' THEN
                           FLOOR(p.amount * 100 * u.w / SUM(u.w) OVER ()) / 100
                       ELSE  -- percentage
                           FLOOR(p.amount * FLOOR(100 * u.w / SUM(u.w) OVER ())) / 100
                   END AS share
            FROM (SELECT x.user_id, x.pos,
                         0.6 + 0.8 * pg_temp.rnd(p.seed || '/w/' || x.user_id) AS w
                  FROM UNNEST(p.participants) WITH ORDINALITY AS x(user_id, pos)) u
        ) s;

        SELECT SUM(share_amount) INTO shares_sum
        FROM expense_shares WHERE expense_id = new_id;

        IF shares_sum IS DISTINCT FROM p.amount THEN
            RAISE EXCEPTION 'Shares of expense % add up to %, not %', new_id, shares_sum, p.amount;
        END IF;
    END LOOP;
END $$;

DROP FUNCTION pg_temp.rnd(TEXT);

COMMIT;

-- Summary
SELECT 'expenses' AS table_name, COUNT(*) AS row_count FROM expenses
UNION ALL SELECT 'expense_shares', COUNT(*) FROM expense_shares
UNION ALL SELECT 'converted reservations', COUNT(reservation_id) FROM expenses
UNION ALL SELECT 'linked to an activity', COUNT(activity_id) FROM expenses;

SELECT split_method, COUNT(*) AS expenses FROM expenses GROUP BY split_method ORDER BY split_method;
