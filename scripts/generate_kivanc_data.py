"""Generates sql/data/01_kivanc_users_and_reference.sql.

Owner: Kıvanç Yavuz
Tables: currencies, users, expense_categories, activity_types

Run from the repository root:
    python scripts/generate_kivanc_data.py

The output is a plain SQL file, so teammates only need psql to load it.
Faker uses a fixed seed, so the same people are generated every time.

Fixed user IDs (the table is empty before this file runs, so identities
start at 1). Other seed files can rely on these:
    1, 2   admin accounts
    3      demo regular user
    4-76   active regular users (use these for trips, members, expenses)
    77-80  deactivated users (do not use them as trip creators or members)
"""

import os
import random
from datetime import datetime, timedelta

from faker import Faker
from werkzeug.security import generate_password_hash

OUTPUT = os.path.join("sql", "data", "01_kivanc_users_and_reference.sql")
USER_COUNT = 80
DEACTIVATED_IDS = range(77, 81)

# Generated names that are replaced before use, so the sample data does not
# contain surnames associated with public or political figures.
NAME_REPLACEMENTS = {
    "Fatinur Öcalan": "Fatinur Yılmaz",
    "Erseç Öcalan": "Erseç Çelik",
}

# Demo logins. Everyone else gets DEFAULT_PASSWORD.
ADMIN_PASSWORD = "Admin123!"
DEMO_PASSWORD = "Demo123!"
DEFAULT_PASSWORD = "Password123!"

# Central Bank of the Republic of Türkiye indicative rates, ForexBuying,
# bulletin 2026/227 of 02.12.2026 (https://www.tcmb.gov.tr/kurlar/today.xml).
# JPY is quoted per 100 units by TCMB, so it is divided by 100 here.
CURRENCIES = [
    ("TRY", "Turkish Lira", "₺", "1"),
    ("USD", "US Dollar", "$", "50.7677"),
    ("EUR", "Euro", "€", "55.1439"),
    ("GBP", "British Pound", "£", "65.9837"),
    ("CHF", "Swiss Franc", "CHF", "59.7221"),
    ("JPY", "Japanese Yen", "¥", "0.314298"),
    ("SEK", "Swedish Krona", "kr", "4.9055"),
    ("NOK", "Norwegian Krone", "kr", "5.1629"),
    ("DKK", "Danish Krone", "kr", "7.3670"),
    ("CAD", "Canadian Dollar", "C$", "35.5613"),
]
CURRENCY_DATE = "2026-12-02 15:30:00"

# (name, description, is_active)
EXPENSE_CATEGORIES = [
    ("Food & Drinks", "Restaurants, cafes, groceries and snacks", True),
    ("Accommodation", "Hotels, hostels and rented apartments", True),
    ("Transport", "Flights, trains, buses, taxis and fuel", True),
    ("Activities & Tickets", "Museums, tours, events and entrance fees", True),
    ("Shopping", "Souvenirs, clothes and personal purchases", True),
    ("Nightlife", "Bars, clubs and concerts", True),
    ("Health", "Pharmacy and medical costs", True),
    ("Communication", "SIM cards, roaming and internet", True),
    ("Fees & Insurance", "Visa fees, travel insurance and bank fees", True),
    ("Other", "Expenses that fit no other category", False),
]

ACTIVITY_TYPES = [
    ("Museum", "Museums and galleries", True),
    ("Tour", "Guided city walks and tours", True),
    ("Dinner", "Group dinners and food experiences", True),
    ("Hiking", "Hikes and nature walks", True),
    ("Beach", "Beach and swimming days", True),
    ("Concert", "Concerts and live music", True),
    ("Sightseeing", "Landmarks and viewpoints", True),
    ("Shopping", "Markets and shopping streets", True),
    ("Nightlife", "Bars and clubs", True),
    ("Sports", "Sports events and activities", True),
    ("Workshop", "Cooking classes and workshops", True),
    ("Boat Trip", "Ferries and boat tours", False),
]


def q(value):
    """Return a SQL literal for a Python value."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    return "'" + str(value).replace("'", "''") + "'"


def ascii_slug(text):
    text = text.lower().replace("i̇", "i")
    table = str.maketrans("çğıöşüâîû", "cgiosuaiu")
    text = text.translate(table)
    return "".join(ch for ch in text if ch.isalnum() or ch == ".").strip(".")


def build_users():
    fake_tr = Faker("tr_TR")
    fake_en = Faker("en_US")
    Faker.seed(302)
    rng = random.Random(302)

    users = []
    used_emails = set()
    start = datetime(2026, 1, 5, 9, 0, 0)

    fixed = [
        ("Admin One", "admin@teamdynamix.test", ADMIN_PASSWORD, "admin"),
        ("Admin Two", "admin2@teamdynamix.test", ADMIN_PASSWORD, "admin"),
        ("Demo User", "demo@teamdynamix.test", DEMO_PASSWORD, "user"),
    ]

    for user_id in range(1, USER_COUNT + 1):
        created_at = start + timedelta(days=(user_id - 1) * 3, hours=rng.randint(0, 10))
        if user_id <= len(fixed):
            name, email, password, role = fixed[user_id - 1]
            phone = None
            currency = "TRY"
        else:
            fake = fake_tr if rng.random() < 0.7 else fake_en
            name = f"{fake.first_name()} {fake.last_name()}"
            name = NAME_REPLACEMENTS.get(name, name)
            base = ascii_slug(name.replace(" ", "."))
            email = f"{base}@example.com"
            n = 2
            while email in used_emails:
                email = f"{base}{n}@example.com"
                n += 1
            password, role = DEFAULT_PASSWORD, "user"
            phone = f"+90 5{rng.randint(30, 59)} {rng.randint(100, 999)} {rng.randint(10, 99)} {rng.randint(10, 99)}" if rng.random() < 0.8 else None
            currency = rng.choices(["TRY", "EUR", "USD", "GBP"], weights=[75, 12, 10, 3])[0]
        used_emails.add(email)

        is_active = user_id not in DEACTIVATED_IDS
        deactivated_at = created_at + timedelta(days=rng.randint(20, 120)) if not is_active else None

        users.append({
            "full_name": name,
            "email": email,
            "password_hash": generate_password_hash(password),
            "phone": phone,
            "preferred_currency": currency,
            "system_role": role,
            "is_active": is_active,
            "created_at": created_at.strftime("%Y-%m-%d %H:%M:%S"),
            "deactivated_at": deactivated_at.strftime("%Y-%m-%d %H:%M:%S") if deactivated_at else None,
        })
    return users


def main():
    lines = [
        "-- Team Dynamix - BBF 302E",
        "-- Owner: Kıvanç Yavuz",
        "-- Seed data for currencies, users, expense_categories, activity_types.",
        "-- Generated by scripts/generate_kivanc_data.py. Do not edit by hand.",
        "-- Load after sql/schema.sql, on empty tables:",
        "--   psql -U postgres -d team_dynamix -f sql/data/01_kivanc_users_and_reference.sql",
        "--",
        f"-- Demo logins: admin@teamdynamix.test / {ADMIN_PASSWORD},",
        f"-- demo@teamdynamix.test / {DEMO_PASSWORD}, every other user / {DEFAULT_PASSWORD}.",
        "-- User IDs: 1-2 admins, 3 demo user, 4-76 active users, 77-80 deactivated.",
        "",
        "BEGIN;",
        "",
        "INSERT INTO currencies (currency_code, name, symbol, rate_to_try, updated_at) VALUES",
    ]
    rows = [f"    ({q(c)}, {q(n)}, {q(s)}, {r}, {q(CURRENCY_DATE)})" for c, n, s, r in CURRENCIES]
    lines.append(",\n".join(rows) + ";")

    lines += ["", "INSERT INTO expense_categories (name, description, is_active) VALUES"]
    rows = [f"    ({q(n)}, {q(d)}, {q(a)})" for n, d, a in EXPENSE_CATEGORIES]
    lines.append(",\n".join(rows) + ";")

    lines += ["", "INSERT INTO activity_types (name, description, is_active) VALUES"]
    rows = [f"    ({q(n)}, {q(d)}, {q(a)})" for n, d, a in ACTIVITY_TYPES]
    lines.append(",\n".join(rows) + ";")

    lines += ["", "INSERT INTO users (full_name, email, password_hash, phone, preferred_currency,",
              "                   system_role, is_active, created_at, deactivated_at) VALUES"]
    rows = []
    for u in build_users():
        rows.append(
            f"    ({q(u['full_name'])}, {q(u['email'])}, {q(u['password_hash'])}, {q(u['phone'])}, "
            f"{q(u['preferred_currency'])}, {q(u['system_role'])}, {q(u['is_active'])}, "
            f"{q(u['created_at'])}, {q(u['deactivated_at'])})"
        )
    lines.append(",\n".join(rows) + ";")
    lines += ["", "COMMIT;", ""]

    os.makedirs(os.path.dirname(OUTPUT), exist_ok=True)
    with open(OUTPUT, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))
    print(f"Wrote {OUTPUT}")


if __name__ == "__main__":
    main()
