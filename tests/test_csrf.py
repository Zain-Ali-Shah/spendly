"""CSRF protection for every state-changing request."""

import re

import pytest

import database.db as db

DEMO = {"email": "demo@spendly.com", "password": "demo123"}
EXPENSE = {"amount": "10", "category": "Food", "date": "2026-03-15"}


@pytest.fixture
def csrf_client(app, client, monkeypatch):
    monkeypatch.setitem(app.config, "CSRF_ENABLED", True)
    return client


def token_from(client, url):
    page = client.get(url).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([0-9a-f]{64})"', page).group(1)


def sign_in(client):
    token = token_from(client, "/login")
    response = client.post("/login", data={**DEMO, "csrf_token": token})
    assert response.status_code == 302


def expense_count():
    conn = db.get_db()
    try:
        return conn.execute("SELECT COUNT(*) FROM expenses").fetchone()[0]
    finally:
        conn.close()


@pytest.mark.parametrize("url", ["/login", "/register", "/logout"])
@pytest.mark.parametrize("token", [None, "", "wrong", "ü"])
def test_public_post_without_a_valid_token_is_rejected(csrf_client, url, token):
    csrf_client.get("/login")
    data = dict(DEMO) if token is None else {**DEMO, "csrf_token": token}
    assert csrf_client.post(url, data=data).status_code == 400


@pytest.mark.parametrize("token", [None, "wrong"])
def test_add_expense_without_a_valid_token_saves_nothing(csrf_client, token):
    sign_in(csrf_client)
    before = expense_count()
    data = dict(EXPENSE) if token is None else {**EXPENSE, "csrf_token": token}
    assert csrf_client.post("/expenses/add", data=data).status_code == 400
    assert expense_count() == before


def test_add_expense_with_the_form_token_saves(csrf_client):
    sign_in(csrf_client)
    before = expense_count()
    token = token_from(csrf_client, "/expenses/add")
    response = csrf_client.post(
        "/expenses/add", data={**EXPENSE, "csrf_token": token}
    )
    assert response.status_code == 302
    assert expense_count() == before + 1


def test_token_changes_at_sign_in(csrf_client):
    before = token_from(csrf_client, "/login")
    sign_in(csrf_client)
    assert token_from(csrf_client, "/expenses/add") != before


def test_sign_out_form_carries_a_working_token(csrf_client):
    sign_in(csrf_client)
    token = token_from(csrf_client, "/analytics")
    response = csrf_client.post("/logout", data={"csrf_token": token})
    assert response.status_code == 302


def test_signed_out_post_to_a_protected_page_redirects_to_login(csrf_client):
    response = csrf_client.post("/expenses/add", data=EXPENSE)
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")
