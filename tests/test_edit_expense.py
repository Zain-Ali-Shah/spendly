import pytest

import database.db as db


# ------------------------------------------------------------------ #
# Helpers                                                             #
# ------------------------------------------------------------------ #

def make_user(email):
    return db.create_user("Test User", email, "s3cure-pass")


def insert_expense(user_id, amount=350.5, category="Food",
                   date="2026-11-01", description="Lunch"):
    conn = db.get_db()
    try:
        cursor = conn.execute(
            "INSERT INTO expenses (user_id, amount, category, date, description)"
            " VALUES (?, ?, ?, ?, ?)",
            (user_id, amount, category, date, description),
        )
        conn.commit()
        return cursor.lastrowid
    finally:
        conn.close()


def raw_row(expense_id):
    conn = db.get_db()
    try:
        return dict(
            conn.execute(
                "SELECT * FROM expenses WHERE id = ?", (expense_id,)
            ).fetchone()
        )
    finally:
        conn.close()


@pytest.fixture
def owner(app):
    return make_user("owner@example.com")


@pytest.fixture
def other(app):
    return make_user("other@example.com")


# ------------------------------------------------------------------ #
# db.get_expense                                                      #
# ------------------------------------------------------------------ #

class TestGetExpense:
    def test_returns_owners_expense(self, owner):
        expense_id = insert_expense(owner)

        assert db.get_expense(owner, expense_id) == {
            "id": expense_id,
            "amount": 350.5,
            "category": "Food",
            "date": "2026-11-01",
            "description": "Lunch",
        }

    def test_other_users_expense_is_none(self, owner, other):
        expense_id = insert_expense(owner)

        assert db.get_expense(other, expense_id) is None

    def test_missing_expense_is_none(self, owner):
        assert db.get_expense(owner, 99999) is None


# ------------------------------------------------------------------ #
# db.update_expense                                                   #
# ------------------------------------------------------------------ #

class TestUpdateExpense:
    def test_updates_owners_expense(self, owner):
        expense_id = insert_expense(owner)

        changed = db.update_expense(
            owner, expense_id, 999.5, "Bills", "2026-12-02", "Rent"
        )

        assert changed is True
        row = raw_row(expense_id)
        assert (row["amount"], row["category"], row["date"], row["description"]) == (
            999.5, "Bills", "2026-12-02", "Rent",
        )

    def test_none_description_is_stored_as_null(self, owner):
        expense_id = insert_expense(owner)

        db.update_expense(owner, expense_id, 10, "Food", "2026-11-01", None)

        assert raw_row(expense_id)["description"] is None

    def test_does_not_touch_owner_or_created_at(self, owner):
        expense_id = insert_expense(owner)
        before = raw_row(expense_id)

        db.update_expense(owner, expense_id, 10, "Bills", "2026-11-05", "x")

        after = raw_row(expense_id)
        assert after["user_id"] == before["user_id"]
        assert after["created_at"] == before["created_at"]

    def test_other_users_expense_is_unchanged(self, owner, other):
        expense_id = insert_expense(owner)
        before = raw_row(expense_id)

        changed = db.update_expense(
            other, expense_id, 1, "Other", "2026-01-01", "hijack"
        )

        assert changed is False
        assert raw_row(expense_id) == before

    def test_missing_expense_returns_false(self, owner):
        assert db.update_expense(
            owner, 99999, 1, "Food", "2026-01-01", None
        ) is False

    def test_resubmitting_identical_values_returns_true(self, owner):
        expense_id = insert_expense(owner)

        assert db.update_expense(
            owner, expense_id, 350.5, "Food", "2026-11-01", "Lunch"
        ) is True


# ------------------------------------------------------------------ #
# Edit route                                                          #
# ------------------------------------------------------------------ #

import re  # noqa: E402

from app import (  # noqa: E402
    AMOUNT_FORMAT_MESSAGE,
    AMOUNT_MAX_MESSAGE,
    AMOUNT_ZERO_MESSAGE,
    CATEGORY_MESSAGE,
    DESCRIPTION_LENGTH_MESSAGE,
    EXPENSE_DATE_MESSAGE,
)

PASSWORD = "s3cure-pass"


def sign_in(client, email):
    response = client.post("/login", data={"email": email, "password": PASSWORD})
    assert response.status_code == 302


def valid_form(**overrides):
    form = {
        "amount": "999.50",
        "category": "Bills",
        "date": "2026-12-02",
        "description": "Rent",
    }
    form.update(overrides)
    return form


def edit_url(expense_id):
    return f"/expenses/{expense_id}/edit"


def input_value(html, name):
    tag = re.search(rf'<(?:input|select)[^>]*name="{name}"[^>]*>', html).group(0)
    match = re.search(r'value="([^"]*)"', tag)
    return match.group(1) if match else ""


@pytest.fixture
def expense_id(owner):
    return insert_expense(owner)


@pytest.fixture
def signed_in(client, owner):
    sign_in(client, "owner@example.com")


class TestAuthAndOwnership:
    def test_signed_out_get_redirects_to_login(self, client, expense_id):
        response = client.get(edit_url(expense_id))

        assert response.status_code == 302
        assert response.headers["Location"].endswith("/login")

    def test_signed_out_post_redirects_and_changes_nothing(
        self, client, expense_id
    ):
        before = raw_row(expense_id)

        response = client.post(edit_url(expense_id), data=valid_form())

        assert response.status_code == 302
        assert response.headers["Location"].endswith("/login")
        assert raw_row(expense_id) == before

    @pytest.mark.parametrize("path", ["/expenses/99999/edit", "/expenses/abc/edit"])
    def test_missing_or_non_numeric_id_is_404(self, client, signed_in, path):
        assert client.get(path).status_code == 404
        assert client.post(path, data=valid_form()).status_code == 404

    def test_other_users_expense_is_404_and_unchanged(
        self, client, other, expense_id
    ):
        sign_in(client, "other@example.com")
        before = raw_row(expense_id)

        get = client.get(edit_url(expense_id))
        post = client.post(edit_url(expense_id), data=valid_form())

        assert get.status_code == 404
        assert post.status_code == 404
        assert b"Lunch" not in get.data
        assert raw_row(expense_id) == before

    def test_forged_user_id_field_is_ignored(
        self, client, signed_in, owner, other, expense_id
    ):
        client.post(edit_url(expense_id), data=valid_form(user_id=str(other)))

        assert raw_row(expense_id)["user_id"] == owner


class TestPrefill:
    def test_form_is_prefilled(self, client, signed_in, expense_id):
        response = client.get(edit_url(expense_id))
        html = response.get_data(as_text=True)

        assert response.status_code == 200
        assert "Edit expense" in html
        assert "Save changes" in html
        assert f'action="{edit_url(expense_id)}"' in html
        assert input_value(html, "amount") == "350.50"
        assert input_value(html, "date") == "2026-11-01"
        assert input_value(html, "description") == "Lunch"
        assert '<option value="Food" selected>' in html
        assert html.count("<option") == 8
        assert 'name="csrf_token"' in html

    @pytest.mark.parametrize(
        "stored, shown", [(12, "12.00"), (1000.0, "1000.00"), (0.01, "0.01")]
    )
    def test_amount_is_shown_with_two_decimals(
        self, client, signed_in, owner, stored, shown
    ):
        expense_id = insert_expense(owner, amount=stored)

        html = client.get(edit_url(expense_id)).get_data(as_text=True)

        assert input_value(html, "amount") == shown

    def test_null_description_shows_empty(self, client, signed_in, owner):
        expense_id = insert_expense(owner, description=None)

        html = client.get(edit_url(expense_id)).get_data(as_text=True)

        assert input_value(html, "description") == ""


class TestValidUpdate:
    def test_update_persists_and_redirects(self, client, signed_in, expense_id):
        response = client.post(edit_url(expense_id), data=valid_form())

        assert response.status_code == 302
        assert response.headers["Location"].endswith("/profile")
        row = raw_row(expense_id)
        assert (row["amount"], row["category"], row["date"], row["description"]) == (
            999.5, "Bills", "2026-12-02", "Rent",
        )
        page = client.get("/profile").get_data(as_text=True)
        assert "Expense updated." in page
        assert "Rs 999.50" in page

    def test_profile_totals_update_and_count_is_unchanged(
        self, client, signed_in, owner, expense_id
    ):
        insert_expense(owner, amount=100, category="Transport")
        before = db.get_summary_stats(owner)

        client.post(edit_url(expense_id), data=valid_form())

        after = db.get_summary_stats(owner)
        assert after["transaction_count"] == before["transaction_count"] == 2
        assert after["total_spent"] == 1099.5
        assert sum(c["pct"] for c in db.get_category_breakdown(owner)) == 100

    def test_blank_description_is_stored_as_null(
        self, client, signed_in, expense_id
    ):
        response = client.post(
            edit_url(expense_id), data=valid_form(description="   ")
        )

        assert response.status_code == 302
        assert raw_row(expense_id)["description"] is None

    def test_boundary_values_are_accepted(self, client, signed_in, expense_id):
        for amount in ("0.01", "10000000.00"):
            response = client.post(
                edit_url(expense_id),
                data=valid_form(amount=amount, description="x" * 200),
            )
            assert response.status_code == 302

    def test_edit_is_not_limited_by_the_hourly_add_limit(
        self, client, signed_in, owner, expense_id
    ):
        for _ in range(db.EXPENSE_HOURLY_LIMIT):
            insert_expense(owner)

        response = client.post(edit_url(expense_id), data=valid_form())

        assert response.status_code == 302


REJECTED = [
    ("amount", "0", AMOUNT_ZERO_MESSAGE),
    ("amount", "-5", AMOUNT_FORMAT_MESSAGE),
    ("amount", "abc", AMOUNT_FORMAT_MESSAGE),
    ("amount", "12.345", AMOUNT_FORMAT_MESSAGE),
    ("amount", "", AMOUNT_FORMAT_MESSAGE),
    ("amount", "nan", AMOUNT_FORMAT_MESSAGE),
    ("amount", "1e3", AMOUNT_FORMAT_MESSAGE),
    ("amount", "10000000.01", AMOUNT_MAX_MESSAGE),
    ("category", "Gambling", CATEGORY_MESSAGE),
    ("category", "", CATEGORY_MESSAGE),
    ("date", "2026-02-30", EXPENSE_DATE_MESSAGE),
    ("date", "20260101", EXPENSE_DATE_MESSAGE),
    ("date", "", EXPENSE_DATE_MESSAGE),
    ("description", "x" * 201, DESCRIPTION_LENGTH_MESSAGE),
]


class TestRejectedUpdate:
    @pytest.mark.parametrize("field, value, message", REJECTED)
    def test_invalid_input_is_rejected(
        self, client, signed_in, expense_id, field, value, message
    ):
        before = raw_row(expense_id)

        response = client.post(
            edit_url(expense_id), data=valid_form(**{field: value})
        )
        html = response.get_data(as_text=True)

        assert response.status_code == 400
        assert html.count('role="alert"') == 1
        assert message.replace("'", "&#39;") in html or message in html
        assert raw_row(expense_id) == before

    def test_other_submitted_values_are_kept_and_escaped(
        self, client, signed_in, expense_id
    ):
        response = client.post(
            edit_url(expense_id),
            data=valid_form(amount="abc", description='<b>"hi"</b>'),
        )
        html = response.get_data(as_text=True)

        assert input_value(html, "date") == "2026-12-02"
        assert "<b>" not in html
        assert "&lt;b&gt;" in html


class TestCsrf:
    @pytest.fixture
    def csrf_client(self, app, client, owner):
        app.config["CSRF_ENABLED"] = True
        return client

    def token(self, client, url):
        html = client.get(url).get_data(as_text=True)
        return re.search(r'name="csrf_token" value="([0-9a-f]{64})"', html).group(1)

    def login(self, client):
        token = self.token(client, "/login")
        response = client.post(
            "/login",
            data={
                "email": "owner@example.com",
                "password": PASSWORD,
                "csrf_token": token,
            },
        )
        assert response.status_code == 302

    def test_missing_and_wrong_token_are_rejected(self, csrf_client, expense_id):
        self.login(csrf_client)
        before = raw_row(expense_id)

        missing = csrf_client.post(edit_url(expense_id), data=valid_form())
        wrong = csrf_client.post(
            edit_url(expense_id), data=valid_form(csrf_token="0" * 64)
        )

        assert missing.status_code == 400
        assert wrong.status_code == 400
        assert raw_row(expense_id) == before

    def test_valid_token_succeeds(self, csrf_client, expense_id):
        self.login(csrf_client)
        token = self.token(csrf_client, edit_url(expense_id))

        response = csrf_client.post(
            edit_url(expense_id), data=valid_form(csrf_token=token)
        )

        assert response.status_code == 302
        assert raw_row(expense_id)["amount"] == 999.5

    def test_signed_out_post_still_redirects(self, csrf_client, expense_id):
        response = csrf_client.post(edit_url(expense_id), data=valid_form())

        assert response.status_code == 302
        assert response.headers["Location"].endswith("/login")


def test_delete_stub_is_unchanged(client):
    assert b"coming in Step 9" in client.get("/expenses/1/delete").data


class TestProfileEditLinks:
    def test_each_row_links_to_its_own_edit_page(
        self, client, signed_in, owner
    ):
        ids = [insert_expense(owner, description=f"Item {n}") for n in range(3)]

        html = client.get("/profile").get_data(as_text=True)

        for expense_id in ids:
            assert html.count(f'href="{edit_url(expense_id)}"') == 1
        assert html.count(">Edit</a>") == 3

    def test_header_and_row_cells_match(self, client, signed_in, owner):
        insert_expense(owner)

        html = client.get("/profile").get_data(as_text=True)
        body = html.split("<tbody>")[1].split("</tbody>")[0]

        assert html.count("<th") == html.split("<tbody>")[0].count("<th")
        assert body.count("<td") == 5 * body.count("<tr")

    def test_link_opens_the_prefilled_form(self, client, signed_in, owner):
        expense_id = insert_expense(owner, description="Zebra snack")
        html = client.get("/profile").get_data(as_text=True)
        href = re.search(
            rf'href="({edit_url(expense_id)})"', html
        ).group(1)

        response = client.get(href)

        assert response.status_code == 200
        assert "Zebra snack" in response.get_data(as_text=True)

    def test_empty_state_has_no_edit_links(self, client, app):
        user = make_user("empty@example.com")
        sign_in(client, "empty@example.com")

        html = client.get("/profile").get_data(as_text=True)

        assert "No expenses yet" in html
        assert ">Edit</a>" not in html
        assert user
