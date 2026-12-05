import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ACTIVE_LINK = b'class="nav-analytics is-active" aria-current="page">Analytics</a>'
INACTIVE_LINK = b'class="nav-analytics">Analytics</a>'


def post_login(client):
    return client.post(
        "/login", data={"email": "demo@spendly.com", "password": "demo123"}
    )


def test_analytics_redirects_signed_out_user_to_login(client):
    response = client.get("/analytics")

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


def test_analytics_redirect_shows_sign_in_message(client):
    response = client.get("/analytics", follow_redirects=True)

    assert response.request.path == "/login"
    assert b"Please sign in to continue." in response.data


def test_stale_session_cannot_view_analytics(client):
    with client.session_transaction() as sess:
        sess["user_id"] = 999999

    response = client.get("/analytics")

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


def test_signed_in_user_sees_coming_soon_page(client):
    post_login(client)

    response = client.get("/analytics")

    assert response.status_code == 200
    assert b"Coming Soon" in response.data
    assert b"Advanced Analytics" in response.data
    assert b"powerful insights and" in response.data
    assert b"crafting something special" in response.data
    assert b"css/analytics.css" in response.data


def test_navbar_hides_analytics_link_when_signed_out(client):
    response = client.get("/")

    assert b">Analytics</a>" not in response.data


def test_navbar_analytics_link_is_inactive_on_other_pages(client):
    post_login(client)

    response = client.get("/profile")

    assert INACTIVE_LINK in response.data
    assert b"is-active" not in response.data


def test_navbar_analytics_link_is_active_on_analytics(client):
    post_login(client)

    response = client.get("/analytics")

    assert ACTIVE_LINK in response.data


def test_analytics_css_has_no_hex_colours():
    css = (PROJECT_ROOT / "static" / "css" / "analytics.css").read_text(
        encoding="utf-8"
    )

    assert re.search(r"#[0-9a-fA-F]{3,8}\b", css) is None
