-- Team Dynamix - BBF 302E
-- Owner: Burak Ceylan
-- Tables: trips, trip_destinations, trip_members, trip_invitations
-- Matches Milestone 2, Section 6, Tables 5-8, with the time-zone change of
-- Milestone 3 (TA feedback):
--   * every stop stores the IANA time zone of its city (e.g. 'Asia/Tokyo');
--   * moments (created_at, archived_at, joined_at, sent_at, responded_at) are
--     TIMESTAMPTZ, so they are comparable whatever the server's time zone is;
--   * trip_timezone() / trip_local_now() give the local clock of a trip, so
--     "today", "ongoing" and "next activity" are decided in the trip's own
--     time zone, and other modules can convert local wall-clock times
--     (reservations, activities) with AT TIME ZONE.

-- Every session of this database uses the group's home time zone, so times
-- written without a zone (sample data, TIMESTAMP columns of other modules)
-- mean the same moment in psql and in Flask, whatever the server's setting is.
DO $$
BEGIN
    EXECUTE format('ALTER DATABASE %I SET timezone TO %L', current_database(), 'Europe/Istanbul');
END $$;
SET timezone TO 'Europe/Istanbul';

-- TRUE for a valid IANA Region/City time-zone name such as 'Europe/Istanbul'.
-- Abbreviations ('EST') and offsets ('UTC+3', 'Etc/GMT+3') are refused: they
-- ignore daylight saving, and in 'Etc/GMT+3' the sign is even inverted (UTC-3).
CREATE OR REPLACE FUNCTION is_valid_timezone(tz TEXT) RETURNS BOOLEAN
LANGUAGE plpgsql STABLE AS $$
BEGIN
    IF tz IS NULL OR tz !~ '^(Africa|America|Antarctica|Asia|Atlantic|Australia|Europe|Indian|Pacific)(/[A-Za-z0-9_+-]+)+$' THEN
        RETURN FALSE;
    END IF;
    PERFORM now() AT TIME ZONE tz;      -- raises for an unknown zone
    RETURN TRUE;
EXCEPTION WHEN invalid_parameter_value THEN
    RETURN FALSE;
END $$;

CREATE TABLE trips (
    trip_id        INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name           VARCHAR(100) NOT NULL,
    description    TEXT,
    start_date     DATE         NOT NULL,       -- local calendar dates of the trip
    end_date       DATE         NOT NULL,
    base_currency  CHAR(3)      NOT NULL REFERENCES currencies(currency_code),
    status         VARCHAR(10)  NOT NULL DEFAULT 'active'
                                CHECK (status IN ('active', 'archived')),
    created_by     INTEGER      NOT NULL REFERENCES users(user_id),
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    archived_at    TIMESTAMPTZ,
    CONSTRAINT trips_dates_check       CHECK (end_date >= start_date),
    CONSTRAINT trips_archived_at_check CHECK (status = 'active' OR archived_at IS NOT NULL)
);

CREATE TABLE trip_destinations (
    destination_id  INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    trip_id         INTEGER      NOT NULL
                                 REFERENCES trips(trip_id) ON DELETE CASCADE,
    city            VARCHAR(100) NOT NULL,
    country         VARCHAR(100) NOT NULL,
    timezone        VARCHAR(64)  NOT NULL CHECK (is_valid_timezone(timezone)),
    arrival_date    DATE         NOT NULL,
    departure_date  DATE         NOT NULL,
    stop_order      SMALLINT     NOT NULL CHECK (stop_order > 0),
    CONSTRAINT trip_destinations_dates_check CHECK (departure_date >= arrival_date),
    UNIQUE (trip_id, stop_order)
);

CREATE TABLE trip_members (
    trip_id      INTEGER     NOT NULL
                             REFERENCES trips(trip_id) ON DELETE CASCADE,
    user_id      INTEGER     NOT NULL REFERENCES users(user_id),
    member_role  VARCHAR(10) NOT NULL DEFAULT 'member'
                             CHECK (member_role IN ('organizer', 'member')),
    joined_at    TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (trip_id, user_id)
);

CREATE TABLE trip_invitations (
    invitation_id    INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    trip_id          INTEGER     NOT NULL
                                 REFERENCES trips(trip_id) ON DELETE CASCADE,
    invited_user_id  INTEGER     NOT NULL REFERENCES users(user_id),
    invited_by       INTEGER     NOT NULL REFERENCES users(user_id),
    status           VARCHAR(10) NOT NULL DEFAULT 'pending'
                                 CHECK (status IN ('pending', 'accepted',
                                                   'declined', 'cancelled')),
    sent_at          TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    responded_at     TIMESTAMPTZ,
    CONSTRAINT trip_invitations_not_self_check   CHECK (invited_by <> invited_user_id),
    CONSTRAINT trip_invitations_answer_time_check CHECK (responded_at IS NULL OR responded_at >= sent_at)
);

-- At most one pending invitation per user and trip (FR-09).
CREATE UNIQUE INDEX uq_one_pending_invitation
    ON trip_invitations (trip_id, invited_user_id)
    WHERE status = 'pending';

-- The time zone a trip is in on a given local day, chosen by the stops' dates
-- (not their order on the route): the stop that covers the day (on a travel
-- day the one just arrived at), else the stop left most recently, else, before
-- the trip, the first stop. A trip without stops uses the group's home zone,
-- Europe/Istanbul.
CREATE OR REPLACE FUNCTION trip_timezone(p_trip_id INTEGER, p_day DATE)
RETURNS TEXT LANGUAGE sql STABLE AS $$
    SELECT COALESCE(
        (SELECT d.timezone FROM trip_destinations d
         WHERE d.trip_id = p_trip_id
         ORDER BY CASE WHEN p_day BETWEEN d.arrival_date AND d.departure_date
                       THEN p_day - d.arrival_date                -- 0..n: latest arrival
                       WHEN d.departure_date < p_day
                       THEN 100000 + (p_day - d.departure_date)   -- stop already left
                       ELSE 200000 + (d.arrival_date - p_day)     -- stop still ahead
                  END,
                  d.stop_order DESC
         LIMIT 1),
        'Europe/Istanbul')
$$;

-- The wall-clock time where the trip is right now (TIMESTAMP, no zone), e.g.
-- for "is this trip ongoing?" or "what is the next activity?".
CREATE OR REPLACE FUNCTION trip_local_now(p_trip_id INTEGER)
RETURNS TIMESTAMP LANGUAGE sql STABLE AS $$
    SELECT now() AT TIME ZONE trip_timezone(p_trip_id, CURRENT_DATE)
$$;
