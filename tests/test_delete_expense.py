import re

import pytest

import app as app_module
import database.db as db

PASSWORD = "s3cure-pass"


# ------------------------------------------------------------------ #
# Helpers                                                             #
# ------------------------------------------------------------------ #

def make_user(email):
    return db.create_user("Test User", email, PASSWORD)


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


def row_exists(expense_id):
    conn = db.get_db()
    try:
        return conn.execute(
            "SELECT 1 FROM expenses WHERE id = ?", (expense_id,)
        ).fetchone() is not None
    finally:
        conn.close()


def sign_in(client, email):
    response = client.post("/login", data={"email": email, "password": PASSWORD})
    assert response.status_code == 302


def delete_url(expense_id):
    return f"/expenses/{expense_id}/delete"


@pytest.fixture
def owner(app):
    return make_user("owner@example.com")


@pytest.fixture
def other(app):
    return make_user("other@example.com")


@pytest.fixture
def expense_id(owner):
    return insert_expense(owner)


@pytest.fixture
def signed_in(client, owner):
    sign_in(client, "owner@example.com")


# ------------------------------------------------------------------ #
# db.delete_expense                                                   #
# ------------------------------------------------------------------ #

class TestDeleteExpenseHelper:
    def test_deletes_only_that_row(self, owner):
        target = insert_expense(owner)
        sibling = insert_expense(owner)

        assert db.delete_expense(owner, target) is True
        assert not row_exists(target)
        assert row_exists(sibling)

    def test_other_users_expense_survives(self, other, expense_id):
        assert db.delete_expense(other, expense_id) is False
        assert row_exists(expense_id)

    def test_missing_expense_returns_false(self, owner):
        assert db.delete_expense(owner, 99999) is False

    def test_second_delete_returns_false(self, owner, expense_id):
        db.delete_expense(owner, expense_id)

        assert db.delete_expense(owner, expense_id) is False


# ------------------------------------------------------------------ #
# Access                                                              #
# ------------------------------------------------------------------ #

class TestAccess:
    @pytest.mark.parametrize("method", ["get", "post"])
    def test_signed_out_redirects_to_login(self, client, expense_id, method):
        response = getattr(client, method)(delete_url(expense_id))

        assert response.status_code == 302
        assert response.headers["Location"].endswith("/login")
        assert row_exists(expense_id)

    @pytest.mark.parametrize("method", ["get", "post"])
    @pytest.mark.parametrize("bad_id", [99999, "abc"])
    def test_unknown_id_is_404(self, client, signed_in, method, bad_id):
        assert getattr(client, method)(delete_url(bad_id)).status_code == 404

    @pytest.mark.parametrize("method", ["get", "post"])
    def test_other_users_expense_is_404(self, client, other, expense_id, method):
        sign_in(client, "other@example.com")

        response = getattr(client, method)(delete_url(expense_id))

        assert response.status_code == 404
        assert "Lunch" not in response.get_data(as_text=True)
        assert row_exists(expense_id)


# ------------------------------------------------------------------ #
# Confirmation page                                                   #
# ------------------------------------------------------------------ #

class TestConfirmationPage:
    def test_shows_the_expense_without_deleting_it(
        self, client, signed_in, expense_id
    ):
        response = client.get(delete_url(expense_id))
        html = response.get_data(as_text=True)

        assert response.status_code == 200
        for text in ("01 Nov 2026", "Lunch", "Food", "Rs 350.50",
                     "cannot be undone"):
            assert text in html
        assert f'action="{delete_url(expense_id)}"' in html
        assert 'href="/profile" class="btn-ghost delete-cancel"' in html
        assert row_exists(expense_id)

    def test_empty_description_shows_a_dash(self, client, signed_in, owner):
        expense_id = insert_expense(owner, description=None)

        html = client.get(delete_url(expense_id)).get_data(as_text=True)

        assert "<dd>—</dd>" in html

    def test_description_is_escaped(self, client, signed_in, owner):
        expense_id = insert_expense(owner, description="<b>x</b>")

        html = client.get(delete_url(expense_id)).get_data(as_text=True)

        assert "<b>x</b>" not in html
        assert "&lt;b&gt;x&lt;/b&gt;" in html

    def test_head_request_deletes_nothing(self, client, signed_in, expense_id):
        assert client.head(delete_url(expense_id)).status_code == 200
        assert row_exists(expense_id)


# ------------------------------------------------------------------ #
# Deleting                                                            #
# ------------------------------------------------------------------ #

class TestDelete:
    def test_removes_only_that_row_and_redirects(
        self, client, signed_in, owner, expense_id
    ):
        sibling = insert_expense(owner)

        response = client.post(delete_url(expense_id))

        assert response.status_code == 302
        assert response.headers["Location"].endswith("/profile")
        assert not row_exists(expense_id)
        assert row_exists(sibling)

    def test_flashes_confirmation(self, client, signed_in, expense_id):
        response = client.post(delete_url(expense_id), follow_redirects=True)

        assert "Expense deleted." in response.get_data(as_text=True)

    def test_repeated_post_is_404(self, client, signed_in, owner, expense_id):
        sibling = insert_expense(owner)
        client.post(delete_url(expense_id))

        assert client.post(delete_url(expense_id)).status_code == 404
        assert row_exists(sibling)

    def test_forged_user_id_cannot_delete_another_users_row(
        self, client, owner, other, expense_id
    ):
        sign_in(client, "other@example.com")

        response = client.post(delete_url(expense_id), data={"user_id": owner})

        assert response.status_code == 404
        assert row_exists(expense_id)

    def test_forged_user_id_is_ignored_for_the_owner(
        self, client, signed_in, other, expense_id
    ):
        response = client.post(delete_url(expense_id), data={"user_id": other})

        assert response.status_code == 302
        assert not row_exists(expense_id)

    def test_row_removed_after_lookup_is_404(
        self, client, signed_in, expense_id, monkeypatch
    ):
        def get_then_remove(user_id, wanted_id):
            expense = db.get_expense(user_id, wanted_id)
            db.delete_expense(user_id, wanted_id)
            return expense

        monkeypatch.setattr(app_module, "get_expense", get_then_remove)

        assert client.post(delete_url(expense_id)).status_code == 404


# ------------------------------------------------------------------ #
# CSRF                                                                #
# ------------------------------------------------------------------ #

class TestCsrf:
    @pytest.fixture
    def csrf_client(self, app, client, owner):
        app.config["CSRF_ENABLED"] = True
        return client

    def token(self, client, url):
        html = client.get(url).get_data(as_text=True)
        return re.search(r'name="csrf_token" value="([0-9a-f]{64})"', html).group(1)

    def login(self, client):
        response = client.post(
            "/login",
            data={
                "email": "owner@example.com",
                "password": PASSWORD,
                "csrf_token": self.token(client, "/login"),
            },
        )
        assert response.status_code == 302

    @pytest.mark.parametrize("data", [{}, {"csrf_token": "0" * 64}])
    def test_missing_or_wrong_token_is_rejected(
        self, csrf_client, expense_id, data
    ):
        self.login(csrf_client)

        response = csrf_client.post(delete_url(expense_id), data=data)

        assert response.status_code == 400
        assert row_exists(expense_id)

    def test_token_from_the_page_deletes(self, csrf_client, expense_id):
        self.login(csrf_client)
        token = self.token(csrf_client, delete_url(expense_id))

        response = csrf_client.post(
            delete_url(expense_id), data={"csrf_token": token}
        )

        assert response.status_code == 302
        assert not row_exists(expense_id)

    def test_signed_out_post_redirects(self, csrf_client, expense_id):
        response = csrf_client.post(delete_url(expense_id))

        assert response.status_code == 302
        assert response.headers["Location"].endswith("/login")
        assert row_exists(expense_id)


# ------------------------------------------------------------------ #
# Profile page                                                        #
# ------------------------------------------------------------------ #

class TestProfile:
    def test_each_row_links_to_its_own_delete_page(
        self, client, signed_in, owner
    ):
        ids = [insert_expense(owner) for _ in range(3)]

        html = client.get("/profile").get_data(as_text=True)

        for expense_id in ids:
            assert html.count(f'href="{delete_url(expense_id)}"') == 1
        assert html.count(">Delete</a>") == 3

    def test_totals_and_breakdown_update(self, client, signed_in, owner):
        insert_expense(owner, amount=100, category="Food")
        bills = insert_expense(owner, amount=300, category="Bills")

        client.post(delete_url(bills))
        html = client.get("/profile").get_data(as_text=True)

        assert "Rs 100.00" in html
        assert "Rs 300.00" not in html
        assert "Bills" not in html
        assert "100%" in html
        assert db.get_summary_stats(owner)["transaction_count"] == 1

    def test_deleting_the_last_expense_shows_empty_states(
        self, client, signed_in, expense_id
    ):
        client.post(delete_url(expense_id))
        html = client.get("/profile").get_data(as_text=True)

        assert "Rs 0.00" in html
        assert "No expenses yet" in html
        assert "No spending to break down yet." in html
