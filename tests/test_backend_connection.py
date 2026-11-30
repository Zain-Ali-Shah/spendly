import re

import pytest

import database.db as db

DEMO_EMAIL = "demo@spendly.com"
DEMO_PASSWORD = "demo123"
NEW_PASSWORD = "s3cure-pass"
CATEGORIES = [
    "Bills", "Shopping", "Food", "Entertainment", "Health", "Transport", "Other",
]


@pytest.fixture
def demo_id(app):
    return db.get_user_by_email(DEMO_EMAIL)["id"]


@pytest.fixture
def new_id(app):
    return db.create_user("Ayesha Khan", "ayesha@example.com", NEW_PASSWORD)


def add_expense(user_id, amount, category="Food", date="2026-11-01",
                description="Lunch"):
    conn = db.get_db()
    try:
        conn.execute(
            "INSERT INTO expenses (user_id, amount, category, date, description)"
            " VALUES (?, ?, ?, ?, ?)",
            (user_id, amount, category, date, description),
        )
        conn.commit()
    finally:
        conn.close()


def profile_page(client, email=DEMO_EMAIL, password=DEMO_PASSWORD):
    client.post("/login", data={"email": email, "password": password})
    response = client.get("/profile")
    assert response.status_code == 200
    return response.get_data(as_text=True)


def stat_values(page):
    return re.findall(r'class="profile-stat-value">([^<]*)<', page)


def shares(page):
    return [int(v) for v in re.findall(r'profile-category-share">(\d+)%<', page)]


# ------------------------------------------------------------------ #
# get_profile_user                                                    #
# ------------------------------------------------------------------ #

def set_created_at(user_id, value):
    conn = db.get_db()
    try:
        conn.execute(
            "UPDATE users SET created_at = ? WHERE id = ?", (value, user_id)
        )
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize(
    ("created_at", "expected"),
    [
        ("2026-01-26 10:15:00", "January 2026"),
        ("2025-11-03", "November 2025"),
        (None, ""),
        ("", ""),
        ("not a date", ""),
    ],
)
def test_get_profile_user(new_id, created_at, expected):
    set_created_at(new_id, created_at)

    assert db.get_profile_user(new_id) == {
        "name": "Ayesha Khan",
        "email": "ayesha@example.com",
        "member_since": expected,
    }


def test_get_profile_user_unknown_id(app):
    assert db.get_profile_user(999999) is None


# ------------------------------------------------------------------ #
# get_summary_stats                                                   #
# ------------------------------------------------------------------ #

def test_summary_for_seed_user(demo_id):
    assert db.get_summary_stats(demo_id) == {
        "total_spent": 18200.00,
        "transaction_count": 8,
        "top_category": "Bills",
    }


def test_summary_without_expenses(new_id):
    assert db.get_summary_stats(new_id) == {
        "total_spent": 0,
        "transaction_count": 0,
        "top_category": "—",
    }


def test_top_category_is_by_amount_not_count(new_id):
    add_expense(new_id, 100, "Food")
    add_expense(new_id, 100, "Food")
    add_expense(new_id, 500, "Health")

    assert db.get_summary_stats(new_id)["top_category"] == "Health"


def test_top_category_tie_is_exact_and_alphabetical(new_id):
    # As floats 0.10 + 0.20 != 0.30, which would break the tie.
    add_expense(new_id, 0.10, "Transport")
    add_expense(new_id, 0.20, "Transport")
    add_expense(new_id, 0.30, "Food")

    assert db.get_summary_stats(new_id)["top_category"] == "Food"
    assert db.get_summary_stats(new_id)["total_spent"] == 0.60
    assert [c["name"] for c in db.get_category_breakdown(new_id)] == [
        "Food", "Transport",
    ]


# ------------------------------------------------------------------ #
# get_recent_transactions                                             #
# ------------------------------------------------------------------ #

def test_recent_transactions_newest_first(demo_id):
    rows = db.get_recent_transactions(demo_id)

    assert len(rows) == 8
    assert all(
        set(row) == {"date", "description", "category", "amount"} for row in rows
    )
    assert [row["date"] for row in rows] == sorted(
        (row["date"] for row in rows), reverse=True
    )
    assert rows[0]["description"] == "Dinner out"
    assert rows[-1]["description"] == "Groceries"


def test_recent_transactions_without_expenses(new_id):
    assert db.get_recent_transactions(new_id) == []


def test_recent_transactions_same_date_latest_insert_first(new_id):
    add_expense(new_id, 1, description="first")
    add_expense(new_id, 2, description="second")

    assert [r["description"] for r in db.get_recent_transactions(new_id)] == [
        "second", "first",
    ]


def test_limit_applies_to_list_but_not_to_stats(new_id):
    for day in range(1, 13):
        add_expense(new_id, 10, date=f"2026-11-{day:02d}")

    rows = db.get_recent_transactions(new_id)

    assert len(rows) == 10
    assert rows[0]["date"] == "2026-11-12"
    assert rows[-1]["date"] == "2026-11-03"
    assert len(db.get_recent_transactions(new_id, limit=3)) == 3
    assert db.get_summary_stats(new_id)["transaction_count"] == 12
    assert db.get_summary_stats(new_id)["total_spent"] == 120


# ------------------------------------------------------------------ #
# get_category_breakdown                                              #
# ------------------------------------------------------------------ #

def test_breakdown_for_seed_user(demo_id):
    rows = db.get_category_breakdown(demo_id)

    assert [row["name"] for row in rows] == CATEGORIES
    assert [row["amount"] for row in rows] == sorted(
        (row["amount"] for row in rows), reverse=True
    )
    assert all(type(row["pct"]) is int for row in rows)
    assert sum(row["pct"] for row in rows) == 100
    assert rows[0] == {"name": "Bills", "amount": 6500.00, "pct": 36}


def test_breakdown_largest_category_absorbs_rounding(new_id):
    for category in ("Food", "Bills", "Health"):
        add_expense(new_id, 100, category)

    assert [row["pct"] for row in db.get_category_breakdown(new_id)] == [34, 33, 33]


def test_breakdown_without_expenses(new_id):
    assert db.get_category_breakdown(new_id) == []


def test_breakdown_with_zero_total(new_id):
    add_expense(new_id, 0)

    assert db.get_category_breakdown(new_id) == []


def test_queries_are_scoped_to_the_user(demo_id, new_id):
    add_expense(new_id, 99999, "Travel", description="Someone else's")

    assert db.get_summary_stats(demo_id)["total_spent"] == 18200.00
    assert "Travel" not in [c["name"] for c in db.get_category_breakdown(demo_id)]
    assert "Someone else's" not in [
        r["description"] for r in db.get_recent_transactions(demo_id)
    ]
    assert db.get_summary_stats(new_id)["transaction_count"] == 1


# ------------------------------------------------------------------ #
# GET /profile                                                        #
# ------------------------------------------------------------------ #

def test_profile_signed_out_redirects(client):
    response = client.get("/profile")

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


def test_profile_for_seed_user(client):
    page = profile_page(client)

    assert "Demo User" in page
    assert DEMO_EMAIL in page
    assert stat_values(page) == ["Rs 18,200.00", "8", "Bills"]
    descriptions = [r["description"] for r in db.get_recent_transactions(1)]
    positions = [page.index(f"<td>{d}</td>") for d in descriptions]
    assert positions == sorted(positions)
    assert page.count('<td class="profile-date">') == 8
    assert re.findall(r'profile-category-name">([^<]*)<', page) == CATEGORIES
    assert len(shares(page)) == 7
    assert sum(shares(page)) == 100
    assert "width: 36%" in page
    assert "Rs 6,500.00" in page
    for symbol in ("$", "₹", "£"):
        assert symbol not in page


def test_profile_for_new_user(client, new_id):
    page = profile_page(client, "ayesha@example.com", NEW_PASSWORD)

    assert stat_values(page) == ["Rs 0.00", "0", "—"]
    assert "No expenses yet." in page
    assert "No spending to break down yet." in page
    assert "Demo User" not in page


def test_profile_shows_only_own_expenses(client, new_id):
    add_expense(new_id, 250, "Food", description="Chai and samosa")

    page = profile_page(client, "ayesha@example.com", NEW_PASSWORD)
    other = client.get("/profile?user_id=1").get_data(as_text=True)

    assert stat_values(page) == ["Rs 250.00", "1", "Food"]
    assert "Chai and samosa" in page
    assert "Electricity bill" not in page
    assert stat_values(other) == stat_values(page)


def test_profile_null_description_and_escaping(client, new_id):
    add_expense(new_id, 1, date="2026-11-02", description=None)
    add_expense(new_id, 2, date="2026-11-01", description="<script>x</script>")

    page = profile_page(client, "ayesha@example.com", NEW_PASSWORD)

    assert "<td>—</td>" in page
    assert "<script>x</script>" not in page
    assert "&lt;script&gt;x&lt;/script&gt;" in page
