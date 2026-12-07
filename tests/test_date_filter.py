import re

import pytest

import database.db as db
from app import validate_date_range

DEMO_EMAIL = "demo@spendly.com"
NEW_EMAIL = "ayesha@example.com"
NEW_PASSWORD = "s3cure-pass"
FORMAT_MESSAGE = "Please enter dates as YYYY-MM-DD."
ORDER_MESSAGE = "Start date must be on or before end date."
EMPTY_TRANSACTIONS = "No expenses in this date range."
EMPTY_CATEGORIES = "No spending to break down in this date range."
ALL_TIME = ["Rs 1,000.00", "4", "Food"]


@pytest.fixture
def new_id(app):
    return db.create_user("Ayesha Khan", NEW_EMAIL, NEW_PASSWORD)


@pytest.fixture
def expenses(new_id, add_expense):
    add_expense(new_id, 100, "Food", "2026-01-05", "Naan")
    add_expense(new_id, 200, "Bills", "2026-01-10", "Gas bill")
    add_expense(new_id, 300, "Health", "2026-01-20", "Checkup")
    add_expense(new_id, 400, "Food", "2026-02-01", "Groceries")
    return new_id


@pytest.fixture
def sample(new_id, add_expense):
    """The amounts and days of the seed data, pinned to a fixed month."""
    for amount, category, day, description in (
        (1250, "Food", 2, "Groceries"),
        (800, "Transport", 4, "Fuel"),
        (6500, "Bills", 6, "Electricity bill"),
        (1500, "Health", 9, "Pharmacy"),
        (2000, "Entertainment", 12, "Cinema tickets"),
        (4500, "Shopping", 15, "Clothes"),
        (700, "Other", 18, "Miscellaneous"),
        (950, "Food", 22, "Dinner out"),
    ):
        add_expense(new_id, amount, category, f"2025-03-{day:02d}", description)
    return new_id


@pytest.fixture
def many(new_id, add_expense):
    for day in range(1, 13):
        add_expense(new_id, 10, "Food", f"2026-03-{day:02d}", f"Tea {day}")
    return new_id


@pytest.fixture
def signed_in(client, new_id):
    client.post("/login", data={"email": NEW_EMAIL, "password": NEW_PASSWORD})
    return client


def get_profile(client, status=200, **params):
    response = client.get("/profile", query_string=params)
    assert response.status_code == status
    return response.get_data(as_text=True)


def stat_values(page):
    return re.findall(r'class="profile-stat-value">([^<]*)<', page)


def shares(page):
    return [int(v) for v in re.findall(r'profile-category-share">(\d+)%<', page)]


def descriptions(page):
    return re.findall(r"<td>([^<]*)</td>", page)


def field_value(page, name):
    return re.search(rf'name="{name}" value="([^"]*)"', page).group(1)


def category_names(page):
    return re.findall(r'profile-category-name">([^<]*)<', page)


def assert_all_time(page):
    assert stat_values(page) == ALL_TIME
    assert descriptions(page) == ["Groceries", "Checkup", "Gas bill", "Naan"]
    assert category_names(page) == ["Food", "Health", "Bills"]


def assert_error_in_filter_card(page, message):
    card = page[page.index("profile-filter"):page.index("profile-stats")]
    assert 'role="alert"' in card
    assert message in card
    assert has_clear_link(page)


def has_clear_link(page):
    return re.search(r'<a href="/profile" class="btn-ghost">Clear</a>', page) is not None


def snapshot():
    conn = db.get_db()
    try:
        return [tuple(row) for row in conn.execute("SELECT * FROM expenses")]
    finally:
        conn.close()


# ------------------------------------------------------------------ #
# validate_date_range                                                 #
# ------------------------------------------------------------------ #

@pytest.mark.parametrize("raw", [None, "", "   ", " \t\n "])
def test_blank_values_mean_no_bound(raw):
    assert validate_date_range(raw, raw) == (None, None, None)


def test_values_are_stripped():
    assert validate_date_range(" 2026-01-05 ", "2026-01-10\n") == (
        "2026-01-05", "2026-01-10", None,
    )


@pytest.mark.parametrize("value", ["2028-02-29", "0001-01-01", "9999-12-31"])
def test_real_dates_are_accepted(value):
    assert validate_date_range(value, value) == (value, value, None)


@pytest.mark.parametrize("value", [
    "2026-13-01", "2026-02-30", "20260101", "2026-1-5", "abc", "2026-W01-1",
    "0000-01-01", "10000-01-01", "2026-01-01T00:00", "٢٠٢٦-٠١-٠١",
    "2025-02-29", "2026-00-10", "2026-01-00", "2026/01/01", "01-03-2026",
    "2026-01", "2026-01-01x", "2026- 01-01", "２０２６-０１-０１",
    pytest.param("9" * 5000, id="very-long"),
])
def test_invalid_dates_are_rejected(value):
    assert validate_date_range(value, None) == (None, None, FORMAT_MESSAGE)
    assert validate_date_range(None, value) == (None, None, FORMAT_MESSAGE)


def test_valid_field_is_returned_beside_an_invalid_one():
    assert validate_date_range("abc", "2026-01-10") == (
        None, "2026-01-10", FORMAT_MESSAGE,
    )


@pytest.mark.parametrize("raw, expected", [
    (("2026-01-05", ""), ("2026-01-05", None, None)),
    (("", "2026-01-10"), (None, "2026-01-10", None)),
    (("2026-01-05", "abc"), ("2026-01-05", None, FORMAT_MESSAGE)),
])
def test_one_sided_input(raw, expected):
    assert validate_date_range(*raw) == expected


def test_reversed_range_keeps_both_values():
    assert validate_date_range("2026-01-10", "2026-01-05") == (
        "2026-01-10", "2026-01-05", ORDER_MESSAGE,
    )


# ------------------------------------------------------------------ #
# Query helpers                                                       #
# ------------------------------------------------------------------ #

@pytest.mark.parametrize("bounds, total, count", [
    ({}, 1000, 4),
    ({"start_date": "2026-01-05", "end_date": "2026-01-20"}, 600, 3),
    ({"start_date": "2026-01-20"}, 700, 2),
    ({"end_date": "2026-01-10"}, 300, 2),
])
def test_helpers_apply_the_bounds(expenses, bounds, total, count):
    summary = db.get_summary_stats(expenses, **bounds)
    assert (summary["total_spent"], summary["transaction_count"]) == (total, count)
    assert len(db.get_recent_transactions(expenses, **bounds)) == count
    breakdown = db.get_category_breakdown(expenses, **bounds)
    assert sum(row["amount"] for row in breakdown) == total


def test_helpers_take_dates_positionally_and_keep_their_shapes(expenses):
    day = ("2026-01-10", "2026-01-10")
    summary = db.get_summary_stats(expenses, *day)
    (transaction,) = db.get_recent_transactions(expenses, 10, *day)
    (category,) = db.get_category_breakdown(expenses, *day)
    assert set(summary) == {"total_spent", "transaction_count", "top_category"}
    assert set(transaction) == {
        "id", "date", "description", "category", "amount",
    }
    assert category == {"name": "Bills", "amount": 200, "pct": 100}


def test_default_limit_applies_inside_the_range(many):
    assert len(db.get_recent_transactions(many, start_date="2026-03-02")) == 10


@pytest.mark.parametrize("bound", ["start_date", "end_date"])
def test_helpers_bind_dates_as_parameters(expenses, bound):
    demo_id = db.get_user_by_email(DEMO_EMAIL)["id"]
    before = snapshot()
    payload = {bound: "' OR '1'='1'; DROP TABLE expenses;--"}
    assert db.get_summary_stats(expenses, **payload)["total_spent"] <= 1000
    assert len(db.get_recent_transactions(expenses, **payload)) <= 4
    assert db.get_summary_stats(demo_id)["transaction_count"] == 8
    assert snapshot() == before


def test_recent_transactions_limit_applies_inside_the_range(expenses):
    rows = db.get_recent_transactions(expenses, limit=2, end_date="2026-01-20")
    assert [row["description"] for row in rows] == ["Checkup", "Gas bill"]


# ------------------------------------------------------------------ #
# GET /profile                                                        #
# ------------------------------------------------------------------ #

def test_unfiltered_page_shows_form_and_all_time_data(signed_in, expenses):
    page = get_profile(signed_in)
    assert stat_values(page) == ALL_TIME
    assert 'method="get" action="/profile"' in page
    for name, label in (("start_date", "From"), ("end_date", "To")):
        assert f'<label for="{name}">{label}</label>' in page
        assert f'<input type="date" id="{name}"' in page
    assert re.search(r'<button type="submit"[^>]*>Apply</button>', page)
    assert (
        page.index(NEW_EMAIL)
        < page.index('name="start_date"')
        < page.index("Total spent")
    )
    assert field_value(page, "start_date") == ""
    assert field_value(page, "end_date") == ""
    assert not has_clear_link(page)
    assert "most recent of" not in page


@pytest.mark.parametrize("params", [
    {"start_date": "", "end_date": ""},
    {"start_date": ""},
    {"end_date": ""},
    {"start_date": "   ", "end_date": " \t\n "},
])
def test_empty_parameters_behave_as_unfiltered(signed_in, expenses, params):
    page = get_profile(signed_in, **params)
    assert stat_values(page) == ALL_TIME
    assert not has_clear_link(page)


@pytest.mark.parametrize("params, stats, rows", [
    (
        {"start_date": "2026-01-05", "end_date": "2026-01-20"},
        ["Rs 600.00", "3", "Health"],
        ["Checkup", "Gas bill", "Naan"],
    ),
    (
        {"start_date": "2026-01-20"},
        ["Rs 700.00", "2", "Food"],
        ["Groceries", "Checkup"],
    ),
    (
        {"end_date": "2026-01-10"},
        ["Rs 300.00", "2", "Bills"],
        ["Gas bill", "Naan"],
    ),
    (
        {"start_date": "2026-01-20", "end_date": ""},
        ["Rs 700.00", "2", "Food"],
        ["Groceries", "Checkup"],
    ),
    (
        {"start_date": "", "end_date": "2026-01-10"},
        ["Rs 300.00", "2", "Bills"],
        ["Gas bill", "Naan"],
    ),
    (
        {"start_date": "2026-01-10", "end_date": "2026-01-10"},
        ["Rs 200.00", "1", "Bills"],
        ["Gas bill"],
    ),
])
def test_filtered_page(signed_in, expenses, params, stats, rows):
    page = get_profile(signed_in, **params)
    assert stat_values(page) == stats
    assert descriptions(page) == rows
    assert sum(shares(page)) == 100
    assert field_value(page, "start_date") == params.get("start_date", "")
    assert field_value(page, "end_date") == params.get("end_date", "")
    assert has_clear_link(page)
    assert "$" not in page


@pytest.mark.parametrize("params, stats, categories", [
    (
        {"start_date": "2025-03-01", "end_date": "2025-03-09"},
        ["Rs 10,050.00", "4", "Bills"],
        ["Bills", "Health", "Food", "Transport"],
    ),
    (
        {"start_date": "2025-03-04", "end_date": "2025-03-04"},
        ["Rs 800.00", "1", "Transport"],
        ["Transport"],
    ),
    (
        {"start_date": "2025-03-15"},
        ["Rs 6,150.00", "3", "Shopping"],
        ["Shopping", "Food", "Other"],
    ),
    (
        {"end_date": "2025-03-04"},
        ["Rs 2,050.00", "2", "Food"],
        ["Food", "Transport"],
    ),
])
def test_definition_of_done_ranges(signed_in, sample, params, stats, categories):
    page = get_profile(signed_in, **params)
    assert stat_values(page) == stats
    assert category_names(page) == categories
    assert sum(shares(page)) == 100


def test_bounds_exclude_neighbouring_days_across_a_year(
    signed_in, new_id, add_expense
):
    for amount, day in (
        (5, "2024-12-30"), (20, "2024-12-31"), (30, "2025-01-01"), (40, "2025-01-02"),
    ):
        add_expense(new_id, amount, "Food", day, day)
    page = get_profile(signed_in, start_date="2024-12-31", end_date="2025-01-01")
    assert descriptions(page) == ["2025-01-01", "2024-12-31"]
    assert stat_values(page)[:2] == ["Rs 50.00", "2"]


def test_filtered_shares_absorb_the_rounding_difference(
    signed_in, new_id, add_expense
):
    for category in ("Food", "Bills", "Health"):
        add_expense(new_id, 100, category, "2025-06-01", category)
    add_expense(new_id, 999, "Other", "2025-07-01", "Outside")
    page = get_profile(signed_in, end_date="2025-06-30")
    assert shares(page) == [34, 33, 33]


def test_values_are_stripped_and_reload_is_stable(signed_in, expenses):
    params = {"start_date": " 2026-01-05\t", "end_date": "\n2026-01-10 "}
    page = get_profile(signed_in, **params)
    assert field_value(page, "start_date") == "2026-01-05"
    assert field_value(page, "end_date") == "2026-01-10"
    assert get_profile(signed_in, **params) == page


def test_filter_is_not_remembered_and_leaves_the_user_card(signed_in, expenses):
    filtered = get_profile(signed_in, start_date="2026-02-01")
    unfiltered = get_profile(signed_in)
    assert stat_values(unfiltered) == ALL_TIME
    card = re.compile(r'profile-user-info">.*?</p>', re.DOTALL)
    assert card.search(filtered).group() == card.search(unfiltered).group()


def test_form_and_clear_link_follow_the_mount_prefix(signed_in):
    page = signed_in.get(
        "/profile?start_date=2026-01-01",
        environ_overrides={"SCRIPT_NAME": "/mounted"},
    ).get_data(as_text=True)
    assert 'action="/mounted/profile"' in page
    assert '<a href="/mounted/profile" class="btn-ghost">Clear</a>' in page


def test_only_inline_style_is_the_bar_width(signed_in, expenses):
    page = get_profile(signed_in, start_date="2026-01-01")
    styles = re.findall(r'style="([^"]*)"', page)
    assert styles
    assert all(re.fullmatch(r"width: \d+%", style) for style in styles)


@pytest.mark.parametrize("params", [
    {"start_date": "2025-01-01", "end_date": "2025-12-31"},
    {"start_date": "2099-01-01"},
    {"end_date": "1999-12-31"},
])
def test_range_without_expenses(signed_in, expenses, params):
    page = get_profile(signed_in, **params)
    assert stat_values(page) == ["Rs 0.00", "0", "—"]
    assert EMPTY_TRANSACTIONS in page
    assert EMPTY_CATEGORIES in page
    assert 'role="alert"' not in page
    assert has_clear_link(page)


@pytest.mark.parametrize("field", ["start_date", "end_date"])
@pytest.mark.parametrize("value", [
    "2026-13-01", "2026-02-30", "20260101", "2026-1-5", "abc",
])
def test_invalid_date_shows_error_and_all_time_data(
    signed_in, expenses, field, value
):
    page = get_profile(signed_in, 400, **{field: value})
    assert_error_in_filter_card(page, FORMAT_MESSAGE)
    assert_all_time(page)
    assert field_value(page, field) == ""


def test_markup_in_a_date_is_not_reflected(signed_in):
    payload = '"><script>alert(1)</script>'
    page = get_profile(signed_in, 400, start_date=payload, end_date=payload)
    assert "<script>alert" not in page
    assert field_value(page, "start_date") == ""
    assert field_value(page, "end_date") == ""


@pytest.mark.parametrize("bad, good, value", [
    ("start_date", "end_date", "2026-01-10"),
    ("end_date", "start_date", "2026-01-20"),
])
def test_one_invalid_field_applies_neither_bound(
    signed_in, expenses, bad, good, value
):
    page = get_profile(signed_in, 400, **{bad: "abc", good: value})
    assert_all_time(page)
    assert field_value(page, bad) == ""
    assert field_value(page, good) == value


def test_reversed_range_shows_error_and_keeps_values(signed_in, expenses):
    page = get_profile(
        signed_in, 400, start_date="2026-01-20", end_date="2026-01-05"
    )
    assert_error_in_filter_card(page, ORDER_MESSAGE)
    assert_all_time(page)
    assert field_value(page, "start_date") == "2026-01-20"
    assert field_value(page, "end_date") == "2026-01-05"


def test_error_without_expenses_uses_unfiltered_empty_messages(signed_in):
    page = get_profile(signed_in, 400, start_date="abc")
    assert "No expenses yet." in page
    assert EMPTY_TRANSACTIONS not in page


@pytest.mark.parametrize("field", ["start_date", "end_date"])
@pytest.mark.parametrize("payload", [
    "2026-01-01' OR '1'='1",
    "2026-01-01'; DROP TABLE expenses;--",
    "1 UNION SELECT password_hash FROM users",
])
def test_sql_injection_string_is_rejected(signed_in, expenses, field, payload):
    before = snapshot()
    page = get_profile(signed_in, 400, **{field: payload})
    assert_all_time(page)
    assert payload not in page
    assert snapshot() == before


@pytest.mark.parametrize("query", [
    "start_date=2026-01-01",
    "end_date=2026-01-09",
    "start_date=abc",
    "start_date=2026-01-09&end_date=2026-01-01",
])
def test_signed_out_request_redirects_to_login(client, query):
    response = client.get(f"/profile?{query}")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


def test_filtered_request_after_logout_redirects_to_login(signed_in):
    signed_in.post("/logout")
    response = signed_in.get("/profile?start_date=2026-01-01")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


def test_filter_never_includes_another_users_expenses(
    signed_in, expenses, add_expense
):
    demo_id = db.get_user_by_email(DEMO_EMAIL)["id"]
    add_expense(demo_id, 999, "Other", "2026-01-10", "Someone else")
    page = get_profile(
        signed_in, start_date="2026-01-10", end_date="2026-01-10",
        user_id=demo_id, id=demo_id, email=DEMO_EMAIL,
    )
    assert stat_values(page) == ["Rs 200.00", "1", "Bills"]
    assert "Someone else" not in page


@pytest.mark.parametrize("params", [
    {"start_date": "0001-01-01", "end_date": "9999-12-31"},
    {"start_date": "0001-01-01"},
    {"end_date": "9999-12-31"},
])
def test_new_user_sees_no_demo_expenses_for_any_range(signed_in, params):
    page = get_profile(signed_in, **params)
    assert stat_values(page) == ["Rs 0.00", "0", "—"]


@pytest.mark.parametrize("params, matching, newest", [
    ({}, 12, 12),
    ({"start_date": "2026-03-02"}, 11, 12),
    ({"end_date": "2026-03-11"}, 11, 11),
])
def test_note_when_the_list_is_truncated(signed_in, many, params, matching, newest):
    page = get_profile(signed_in, **params)
    note = f"Showing the 10 most recent of {matching} transactions."
    assert page.index("Recent transactions") < page.index(note) < page.index("<table")
    assert descriptions(page) == [f"Tea {d}" for d in range(newest, newest - 10, -1)]


def test_no_note_when_every_match_is_listed(signed_in, many):
    page = get_profile(signed_in, start_date="2026-03-03")
    assert "most recent of" not in page
