# Group Travel Expense & Activity Planner

BBF 302E Database Systems term project, Fall 2026, by **Team Dynamix**.

A Flask web application where a group plans a trip together: destinations,
a day-by-day itinerary, reservations, shared expenses split between members,
balances, settlement suggestions and payments between members.

## Team

| Member | Area | Tables |
| --- | --- | --- |
| Kıvanç Yavuz (Team Leader) | Authentication, user accounts, admin panel | currencies, users, expense_categories, activity_types |
| Burak Ceylan | Trips, destinations, invitations, membership | trips, trip_destinations, trip_members, trip_invitations |
| Furkan Özkan | Activities, itinerary, reservations | activities, activity_participants, reservations |
| Rabia Yıldız | Expenses, expense splitting, reports | expenses, expense_shares |
| Ömer Faruk Güveloğlu | Payments, balances, notifications | payments, notifications |

## Tech stack

- PostgreSQL 16 (compatible with 15+); SQLite is not used
- Python Flask with Jinja2 templates
- psycopg2 with raw, parameterized SQL; no ORM

## Repository structure

```
app/                  Flask application (blueprints: main, auth, admin, trips)
  templates/          Jinja2 templates
  db.py               psycopg2 connection and raw SQL helpers
docs/                 milestone reports and the ER diagram
scripts/              generators for sample data
sql/
  schema.sql          builds the whole database in dependency order
  schema/             CREATE TABLE files, one per member
  data/               sample data, one file per member, loaded in numeric order
  crud/               raw SQL CRUD demos, one file per member (rolled back at the end)
  queries/            complex queries planned in Milestone 2
  tests/              constraint validation tests (rolled back at the end)
run.py                starts the Flask development server
```

## Creating the database

1. Install PostgreSQL 16 and make sure `psql` is on your PATH.
2. Create an empty database:
   ```
   psql -U postgres -c "CREATE DATABASE team_dynamix"
   ```
3. Build all tables from the repository root:
   ```
   psql -U postgres -d team_dynamix -f sql/schema.sql
   ```
   The script first drops existing tables, so it can be run again at any time.
   It creates 15 tables and 33 foreign keys.

## Loading sample data

Load the data files in numeric order, after `sql/schema.sql`:
```
psql -U postgres -d team_dynamix -f sql/data/01_kivanc_users_and_reference.sql
psql -U postgres -d team_dynamix -f sql/data/02_burak_trips.sql
psql -U postgres -d team_dynamix -f sql/data/03_furkan_activities_reservations.sql
psql -U postgres -d team_dynamix -f sql/data/04_rabia_expenses.sql
psql -U postgres -d team_dynamix -f sql/data/05_omer_payments_notifications.sql
```
`05` needs the expense data (`04`) to be loaded first: its payments settle the
balances that the expenses create, and it stops with a message if there are no expenses.

`01` creates 10 currencies, 10 expense categories, 12 activity types and 80 users.
User IDs: 1-2 admins, 3 demo user, 4-76 active users, 77-80 deactivated
(do not use 77-80 as trip creators or members).

Demo logins:

| E-mail | Password | Role |
| --- | --- | --- |
| admin@teamdynamix.test | Admin123! | admin |
| demo@teamdynamix.test | Demo123! | user |
| any other seeded user | Password123! | user |

## Running the Flask application

1. Create a virtual environment and install the packages:
   ```
   python -m venv venv
   venv\Scripts\activate          (Windows)   or   source venv/bin/activate
   pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and write your own PostgreSQL password in it.
   `.env` is in `.gitignore`, so it is never committed.
3. Start the server and open http://127.0.0.1:5000
   ```
   python run.py
   ```
   The home page runs raw SQL against the database and lists the currencies.
   `/auth/register` and `/auth/login` create and check users; `/admin` is only
   open to admin accounts.

## Trips module (FR-06 - FR-10)

Log in and open **My trips** (`/trips/`). Organizers create trips, plan the route
(stops with their time zones), invite registered users by e-mail, change roles and
archive or delete trips; members accept or decline invitations under **Invitations**
and can leave a trip when their balance is zero. The list runs Q-08, leaving and
stepping down run Q-09. SQL: `app/trips/sql.py`, routes: `app/trips/routes.py`.

Time zones: every stop stores the IANA zone of its city (`trip_destinations.timezone`,
e.g. `Asia/Tokyo`); `trip_timezone()` and `trip_local_now()` give a trip's local clock,
so "today", "ongoing" and "next activity" follow the trip's own calendar. Moments in
the trips tables are `TIMESTAMPTZ`, and `sql/schema.sql` sets the database time zone
to `Europe/Istanbul`, so times without a zone mean the same in psql and in Flask.

Constraint tests for the trips tables (all changes are rolled back):
```
psql -U postgres -d team_dynamix -f sql/tests/02_burak_constraint_tests.sql
```
