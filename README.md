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
app/                  Flask application (blueprints: main, auth, account, admin, trips,
                      activities, expenses, payments, notifications)
  templates/          Jinja2 templates
  db.py               psycopg2 connection and raw SQL helpers
docs/                 milestone reports and the ER diagram
scripts/              generators for sample data
sql/
  schema.sql          builds the whole database in dependency order
  schema/             CREATE TABLE files, one per member, and the indexes (06)
  data/               sample data, one file per member, loaded in numeric order
  crud/               raw SQL CRUD demos, one file per member (rolled back at the end)
  queries/            complex queries planned in Milestone 2
  tests/              constraint validation tests (rolled back at the end)
tests/                end-to-end tests that drive the Flask pages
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
   It creates 15 tables and 33 foreign keys, and an index on every foreign key
   (`sql/schema/06_furkan_indexes.sql`, NFR-06).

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
   Visitors see a short introduction of the planner; after logging in you land on
   **My trips**. The sun/moon button in the menu switches between the light and the
   dark theme.
   `/auth/register` and `/auth/login` create and check users; `/admin` is only
   open to admin accounts.

## Accounts and admin panel (FR-01 - FR-05)

- **Register / log in / log out** (`/auth/register`, `/auth/login`, `/auth/logout`, FR-01, FR-02):
  passwords are stored only as Werkzeug hashes; protected pages redirect to the login page.
  Every request re-reads the logged-in user, so a role change or a deactivation by the
  admin takes effect at once.
- **My account** (`/account/`, FR-03): click your name in the menu to edit the name, phone
  and preferred currency, or change the password. **Deactivate** (`/account/deactivate`)
  asks for the password again and is refused while you have an open balance in a trip or
  are the only organizer of a trip (Q-09); the account is soft deleted (`is_active = FALSE`).
- **Admin panel** (`/admin`, admin accounts only, FR-04, FR-05):
  - *Statistics*: users, trips by phase, monthly expenses in TRY (Q-10), most used
    categories and activity types, unused accounts (Q-11).
  - *Users*: search by name or e-mail, filter by role and status; open a user to change the
    role, deactivate / reactivate or delete. Deactivating the only organizer of a trip makes
    the member who joined earliest the new organizer in the same transaction. Accounts with
    trip data cannot be deleted (the foreign keys refuse it), only deactivated.
  - *Currencies*: add, edit the rate, delete unused ones. TRY is the reference currency.
  - *Expense categories / Activity types*: add, edit, activate / deactivate; deleting a used
    value deactivates it instead.

- **CSRF protection** (NFR-03, `app/auth/csrf.py`): every session gets a random token in
  its signed cookie, and every POST form sends it back in a hidden `csrf_token` field
  (`{{ csrf_token() }}` in the templates). A POST without the token, or with a token of
  another session, is refused with HTTP 400 before any view or SQL runs. New POST forms
  must include the field; `tests/csrf_check.py` fails if one is missing.

SQL: `app/admin/sql.py` and `app/account/sql.py`, routes: `app/admin/routes.py`,
`app/account/routes.py`, `app/auth/routes.py`.

Constraint tests for the users and reference tables (all changes are rolled back):
```
psql -U postgres -d team_dynamix -f sql/tests/01_kivanc_constraint_tests.sql
```

CSRF test (checks every POST form and that requests without a valid token are refused;
it changes nothing in the database):
```
python tests/csrf_check.py
```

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

The trip page links to the trip's other pages (daily plan, activities, reservations,
expenses, spending reports, balances and payments) in one section menu.

Rules the trips pages enforce (in the SQL of each change, inside one transaction):
new trip dates may not leave stops, activities, reservations or expenses outside the
trip; the base currency is fixed once expenses or payments exist; archiving cancels
the open invitations and makes the trip read-only; a member leaves (or is removed)
only with a zero balance and no payment waiting for an answer; the last organizer
cannot leave or step down (Q-09).

Constraint tests for the trips tables (all changes are rolled back):
```
psql -U postgres -d team_dynamix -f sql/tests/02_burak_constraint_tests.sql
```

End-to-end test of the trips pages (85 checks: create, stops, invitations, roles,
leaving, archive and delete, the 403/404 answers to members and outsiders, odd input,
concurrent stop adds and text that tries to inject script). It
uses the seed data and the `.env` settings, and deletes the trip it creates:
```
python tests/trips_e2e.py
```

## Activities, daily plan and reservations (FR-11 - FR-15)

Open any trip and click **Daily plan**, **Activities** or **Reservations**; the three
pages share one tab bar (`/activities/trip/<id>/plan`, `/activities/trip/<id>`,
`/activities/trip/<id>/reservations`).

- **Activities** (`/activities/trip/<id>`, FR-11, FR-12): the activities of the trip
  grouped by day, with type, time, location, estimated cost per person and the
  number of members going / maybe / not going (`COUNT(*) FILTER`). Filter by type
  and day; 25 activities per page (`LIMIT / OFFSET`, total with `COUNT(*) OVER ()`).
  The most popular activities, those at least half of the members are going to,
  are listed on top (Q-06).
- **Add, edit, delete** (`/activities/trip/<id>/new`, `/activities/<aid>/edit`,
  `/activities/<aid>/delete`, FR-11): any member of an active trip adds an
  activity and is marked as going in the same transaction. The day must lie within
  the trip and the end time after the start time (checked in Flask and by the
  `CHECK` constraint). Only the member who added an activity or an organizer can
  edit or delete it: the rule is checked for the page and again in the `WHERE`
  clause of the `UPDATE` / `DELETE`. Deleting asks for confirmation with the number
  of answers, notifies the members who said going or maybe, removes the answers
  (`ON DELETE CASCADE`) and keeps the linked reservations and expenses
  (`ON DELETE SET NULL`), all in one transaction.
- **Going / maybe / not going** (`/activities/<aid>/participation`, FR-12): one
  `INSERT ... ON CONFLICT (activity_id, user_id) DO UPDATE` adds or changes the
  answer; the activity page lists every member with their answer.
- **Daily plan** (`/activities/trip/<id>/plan`, FR-13): activities and reservations
  that are not cancelled in one timeline (`UNION ALL`), with today marked in the
  trip's local time (`trip_local_now()`). Activities that overlap in your plan are
  highlighted and listed in a warning (Q-05, self-join on activities).
- **Reservations** (`/activities/trip/<id>/reservations`, `.../reservations/new`,
  `/activities/reservations/<rid>/edit`, `/activities/reservations/<rid>/delete`,
  FR-14, FR-15): filter by type, status and time (upcoming or past, on the trip's
  local clock), 25 per page with the total cost of the filtered reservations per
  currency; add, edit and delete (creator or organizer). A reservation can be
  linked to an activity of the trip; the composite foreign key
  `(trip_id, activity_id)` lets the database refuse an activity of another trip.
  Changing the status notifies the other members (`reservation_status`). Deleting
  a reservation keeps the expense made from it.
- **Turn into an expense** (`/activities/reservations/<rid>/expense`, FR-15): the
  reservations waiting to become an expense (upcoming, not cancelled, no expense
  yet, Q-07) are shown on top. The form suggests a category, the payer and the
  participants; the expense keeps `reservation_id`, its shares are split equally
  with the expenses module's `compute_shares()`, and the shares, the sum check
  (NFR-04) and the notifications run in one transaction. `expenses.reservation_id`
  is `UNIQUE`, so a second conversion is refused.

Non-members of a trip get HTTP 404; members without the right to change a row get
HTTP 403; archived trips are read-only. SQL: `app/activities/sql.py`, routes:
`app/activities/routes.py`.

**Performance and usability (NFR-06, NFR-07).** Every foreign key has an index,
and the lists of a trip have indexes in the order the pages show them
(`sql/schema/06_furkan_indexes.sql`); a test checks that no foreign key is left
without one. Long lists (activities, reservations, expenses, notifications, admin
users) show 25 rows per page. With the sample data every page loads in well under
2 seconds. The pages work from a 360 px wide phone screen: wide tables scroll
inside their own box and the menu becomes one scrollable line, and every form
shows each error next to its field. The interface speaks the user's language: no
table names or requirement codes on the pages. One stylesheet
(`app/static/css/theme.css`) gives every page the same look in a pearl white and a
black theme (the choice is kept in the browser; the first visit follows the
system setting), checked for WCAG AA text contrast; the daily plan is drawn as a
route. A trip shows a picture of the first city on its route that has one. The
pictures are AI-generated and are static files, not data: they are in
`app/static/img/cities/`, named after the city, and `app/covers.py` picks the file;
to add a city, add `<city>.webp` there. Success messages leave by themselves, errors
stay, and every deletion asks first (`app/static/js/messages.js`). The bee
(`app/static/js/bee.js`) is decoration: it can be picked up, is hidden from screen
readers and does not move when the system asks for reduced motion.
Addresses that do not exist, a refused form and server errors show a page in
the same layout with a way back (`app/errors.py`).

Constraint tests for activities, participants and reservations (all changes are rolled back):
```
psql -U postgres -d team_dynamix -f sql/tests/03_furkan_constraint_tests.sql
```

End-to-end test of the activities pages (55 checks: create, answer, edit and delete
activities, the Q-05 clash in the plan, reservations and their status notices, Q-07
and the upcoming filter, turning a reservation into an expense once, 25-row pages,
the 403/404 answers to members and outsiders, the CSRF token and odd input). It uses
the seed data and the `.env` settings, and removes every row it creates:
```
python tests/activities_e2e.py
```

## Expenses and reports (FR-16 - FR-20)

Open any trip and click **Expenses** (`/expenses/trip/<id>`) or **Spending reports**
(`/expenses/trip/<id>/report`).

- **Record an expense and split it** (`/expenses/trip/<id>/new`, FR-16, FR-17):
  any member of an active trip records a description, date (within the trip dates),
  amount, currency, category, payer, optional linked activity and participants.
  Three split methods are supported using exact `Decimal` arithmetic: *equal*
  (leftover cents go to the first participants), *exact amounts* (must sum to the
  amount) and *percentages* (must sum to 100%, last non-zero participant takes any
  rounding cent). An expense in another currency stores the exchange rate to the
  trip's base currency at recording time (NFR-10). The expense, its shares, the
  sum check (`SUM(share_amount) = amount`, NFR-04) and the notifications for the
  participants run in a single transaction; if the check fails everything rolls back.
- **List, filter and open expenses** (`/expenses/trip/<id>`, `/expenses/<eid>`, FR-18):
  filter by category, payer, participant (`EXISTS` on `expense_shares`) and date
  range, with 25 rows per page (`LIMIT / OFFSET`) and the filtered total in the
  trip's base currency (`COUNT(*) OVER ()`, `SUM(...) OVER ()`). Opening an expense
  shows its full breakdown, stored exchange rate and each participant's share.
- **Edit or delete an expense** (`/expenses/<eid>/edit`, `/expenses/<eid>/delete`, FR-19):
  allowed only for the member who recorded it or an organizer of the trip, and only
  while the trip is active (archived trips are read-only). Editing locks the row,
  keeps the stored exchange rate unless the currency changes, replaces the shares in
  one transaction and notifies both old and new participants. Deleting removes the
  expense (shares cascade) and notifies participants in a single CTE statement.
- **Spending reports** (`/expenses/trip/<id>/report`, FR-20):
  total spent, amount paid by the user and the user's own share, followed by
  spending per category with percentage of trip total (Q-03), daily spending with
  running total and involved member count (Q-04), and the member's own spending per
  category compared with the trip average.

Non-members of a trip get HTTP 404; members without edit/delete permission get HTTP 403.
SQL: `app/expenses/sql.py`, routes: `app/expenses/routes.py`.

Constraint tests for expenses and expense shares (all changes are rolled back):
```
psql -U postgres -d team_dynamix -f sql/tests/04_rabia_constraint_tests.sql
```

## Payments, balances and notifications (FR-21 - FR-25)

Log in and open **My money** in the menu, or **Balances & payments** on a trip page.

- **Balances of a trip** (`/payments/trip/<id>`, FR-21, Q-01): every member's balance
  (paid expenses − own share + payments sent − payments received, in the trip's base
  currency, only confirmed payments count). The balances of a trip always add up to 0.
- **Who should pay whom** (FR-22, Q-02): the settlement suggestions, at most members − 1
  payments. *I paid this* next to a suggestion opens the payment form already filled in
  with the part that is not already waiting for confirmation.
- **Record a payment, confirm or reject it** (FR-23): receiver, amount, currency, date,
  method and note. The form is checked in Flask (positive amount with at most two decimals,
  no date after today, at home or at the trip; the receiver must be an active member) and the database CHECKs stay as
  the last line of defence. A payment in another currency gets the exchange rate of that
  moment (NFR-10). The payment starts as *pending* and the receiver is notified in the same
  transaction. Only the receiver can confirm or reject it, only once; one SQL statement
  changes the status and notifies the payer. A rejected payment never changes a balance.
  The answer counts only for the amount the receiver saw: if the payer edited the payment
  in the meantime, nothing changes and the receiver is asked to check the new amount.
- **Edit / withdraw a pending payment** (FR-24): the payer or an organizer of the trip. The
  other side is notified. A confirmed payment is never changed; a mistake is corrected with
  a new payment in the other direction. `updated_at` keeps the moment of the last edit,
  `responded_at` the answer; `payer_id` is also who recorded the payment (NFR-10).
- **My money** (`/payments/`, Q-12): payments to confirm, open balances in all trips
  converted to the user's preferred currency with their total, and my payments that still
  wait. After 3 days the payer can send a **reminder** (FR-25, at most one a day per trip).
  Archived trips are read-only.
- **Notifications** (`/notifications/`, FR-25): the bell in the menu shows the unread count.
  The inbox filters by unread and type, pages 25 at a time; *Open* marks a notification read
  and goes to the page it is about. *Mark all as read*, *Delete* and *Delete read* clean up.
  Other modules create notifications with `notify(cur, user_id, trip_id, type, message)`
  from `app/notifications`, inside their own transaction.

Every query filters on the logged-in user, so a user only sees and changes their own
payments (or, as an organizer, the pending payments of their trip) and notifications;
non-members of a trip get 404. Every change of a payment first locks its trip
(`SELECT ... FOR SHARE`), so it cannot slip in while a member leaves or the trip is archived.
SQL: `app/payments/sql.py`, `app/notifications/sql.py`, routes: `app/payments/routes.py`,
`app/notifications/routes.py`.

Constraint tests for payments and notifications (all changes are rolled back):
```
psql -U postgres -d team_dynamix -f sql/tests/05_omer_constraint_tests.sql
```

End-to-end test of payments, balances and notifications (balances and settlement, form
validation, confirm / reject, edit / withdraw, reminders, the inbox, the 403/404 answers,
and changes made at the same moment). It needs the seed data and the `.env` settings,
registers its own users and trip, and deletes them at the end:
```
python tests/payments_e2e.py
```
