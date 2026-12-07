"""Tests for Step 7: Add Expense (.claude/specs/07-add-expense.md).

The `app` and `add_expense` fixtures come from conftest.py (`add_expense`
inserts a row with SQL); `client` comes from pytest-flask. Every database test
runs against a temporary file, never the real expense_tracker.db.
"""

import re
import sqlite3
from datetime import date
from html.parser import HTMLParser

import pytest

import database.db as db
from app import validate_expense

ADD_URL = "/expenses/add"
PROFILE_URL = "/profile"

DEMO_EMAIL = "demo@spendly.com"
USER_EMAIL = "ayesha@example.com"
OTHER_EMAIL = "bilal@example.com"
PASSWORD = "s3cure-pass"

CATEGORIES = (
    "Food",
    "Transport",
    "Bills",
    "Health",
    "Entertainment",
    "Shopping",
    "Other",
)

FORMAT_MESSAGE = "Please enter a valid amount, for example 350 or 350.50."
ZERO_MESSAGE = "Amount must be greater than zero."
MAX_MESSAGE = "Amount must be at most Rs 10,000,000.00."
CATEGORY_MESSAGE = "Please choose a category."
DATE_MESSAGE = "Please enter the date as YYYY-MM-DD."
DESCRIPTION_MESSAGE = "Description must be at most 200 characters."
ADDED_MESSAGE = "Expense added."
SIGN_IN_MESSAGE = "Please sign in to continue."

BAD_AMOUNTS = [
    "", "   ", "abc", "-5", "-0", "+5", "1e3", "1E3", "nan", "NaN", "inf",
    "Infinity", "-inf", "1,000", ".5", "5.", "12.345", "0.001", "1.2.3",
    "5 0", "1_000", "0x10", "Rs 500", "500 PKR", "٥٠٠", "５００",
]
BAD_CATEGORIES = [
    "", "Travel", "food", "FOOD", " Food", "Food ", "Food,Bills",
    "Choose a category", "' OR '1'='1",
]
BAD_DATES = [
    "", "   ", "2026-02-30", "2025-02-29", "2026-13-01", "2026-00-10",
    "2026-01-00", "20260101", "2026-1-5", "01-03-2026", "2026/01/01",
    "2026-01", "2026-W01-1", "2026-01-01T00:00", "0000-01-01", "today",
    "٢٠٢٦-٠١-٠١", "2026-01-01'; DROP TABLE expenses;--",
]


# ------------------------------------------------------------------ #
# HTML helpers                                                        #
# ------------------------------------------------------------------ #

VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "source", "track", "wbr",
}


class Node:
    def __init__(self, tag, attrs, parent):
        self.tag = tag
        self.attrs = attrs
        self.parent = parent
        self.content = []

    def walk(self):
        """Yield every descendant element in document order."""
        for item in self.content:
            if isinstance(item, Node):
                yield item
                yield from item.walk()

    def find_all(self, tag=None, class_=None, **attrs):
        return [
            node for node in self.walk()
            if (tag is None or node.tag == tag)
            and (class_ is None or class_ in node.classes)
            and all(node.attrs.get(key) == value for key, value in attrs.items())
        ]

    def find(self, tag=None, class_=None, **attrs):
        matches = self.find_all(tag, class_, **attrs)
        assert len(matches) == 1, (
            f"Expected one <{tag}> class={class_} {attrs}, found {len(matches)}"
        )
        return matches[0]

    def ancestors(self):
        node = self.parent
        while node is not None:
            yield node
            node = node.parent

    @property
    def classes(self):
        return (self.attrs.get("class") or "").split()

    @property
    def text(self):
        raw = "".join(
            item.text if isinstance(item, Node) else item for item in self.content
        )
        return " ".join(raw.split())


class TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__()
        self.root = Node("document", {}, None)
        self.current = self.root

    def handle_starttag(self, tag, attrs):
        node = Node(tag, dict(attrs), self.current)
        self.current.content.append(node)
        if tag not in VOID_TAGS:
            self.current = node

    def handle_endtag(self, tag):
        node = self.current
        while node is not self.root:
            if node.tag == tag:
                self.current = node.parent
                return
            node = node.parent

    def handle_data(self, data):
        # Keep text nodes unstripped so Node.text can normalise them once.
        self.current.content.append(data)


def parse(html):
    builder = TreeBuilder()
    builder.feed(html)
    builder.close()
    return builder.root


def field(page, name):
    matches = [
        node for node in page.walk()
        if node.tag in ("input", "select", "textarea")
        and node.attrs.get("name") == name
    ]
    assert len(matches) == 1, f"Expected one form field named {name!r}"
    return matches[0]


def label_for(page, control):
    for node in control.ancestors():
        if node.tag == "label":
            return node
    assert control.attrs.get("id"), f"{control.attrs.get('name')} has no label"
    return page.find("label", **{"for": control.attrs["id"]})


def selected_category(page):
    """The value of the explicitly selected option, or '' if none is."""
    chosen = [
        option for option in field(page, "category").find_all("option")
        if "selected" in option.attrs
    ]
    assert len(chosen) <= 1, "Only one category may be selected"
    return chosen[0].attrs.get("value", chosen[0].text) if chosen else ""


def form_values(page):
    return {
        "amount": field(page, "amount").attrs.get("value", ""),
        "category": selected_category(page),
        "date": field(page, "date").attrs.get("value", ""),
        "description": field(page, "description").attrs.get("value", ""),
    }


def expense_form(page):
    forms = [
        form for form in page.find_all("form")
        if form.attrs.get("action", "").endswith(ADD_URL)
    ]
    assert len(forms) == 1, "Expected one add-expense form"
    return forms[0]


def alerts(page):
    return [node.text for node in page.find_all(role="alert")]


def stats(page):
    """[total spent, transaction count, top category] from the profile page."""
    return [node.text for node in page.find_all(class_="profile-stat-value")]


def shares(page):
    return [
        int(node.text.rstrip("%"))
        for node in page.find_all(class_="profile-category-share")
    ]


def transaction_rows(page):
    """Each recent-transaction row as [date, description, category, amount].

    The trailing Edit-link cell is left out.
    """
    rows = []
    for row in page.find_all("tr"):
        cells = [cell.text for cell in row.find_all("td")][:4]
        if cells:
            rows.append(cells)
    return rows


def descriptions(page):
    return [row[1] for row in transaction_rows(page)]


# ------------------------------------------------------------------ #
# Request and database helpers                                        #
# ------------------------------------------------------------------ #

def valid_form(**overrides):
    data = {
        "amount": "350.50",
        "category": "Food",
        "date": "2026-03-15",
        "description": "Chai",
    }
    data.update(overrides)
    return data


def sign_in(client, email, password=PASSWORD):
    response = client.post("/login", data={"email": email, "password": password})
    assert response.status_code == 302, f"Sign in failed for {email}"
    return client


def get_page(client, url, status=200, **kwargs):
    response = client.get(url, **kwargs)
    assert response.status_code == status, f"GET {url}: {response.status_code}"
    return parse(response.get_data(as_text=True))


def expense_rows():
    """Every expense in the test database, oldest id first."""
    conn = db.get_db()
    try:
        return [
            dict(row)
            for row in conn.execute("SELECT * FROM expenses ORDER BY id")
        ]
    finally:
        conn.close()


def rows_for(user_id):
    return [row for row in expense_rows() if row["user_id"] == user_id]


def assert_saved(response):
    assert response.status_code == 302, (
        f"Expected a redirect after saving, got {response.status_code}"
    )
    assert response.headers["Location"].endswith(PROFILE_URL)


def assert_rejected(response, message, before):
    assert response.status_code == 400, f"Expected 400, got {response.status_code}"
    page = parse(response.get_data(as_text=True))
    assert alerts(page) == [message]
    assert expense_rows() == before, "A rejected POST must not change the table"
    return page


def assert_sign_in_redirect(client, response):
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")
    page = get_page(client, "/login")
    assert SIGN_IN_MESSAGE in page.text, "Expected the sign-in message"


@pytest.fixture
def user_id(app):
    return db.create_user("Ayesha Khan", USER_EMAIL, PASSWORD)


@pytest.fixture
def signed_in(client, user_id):
    return sign_in(client, USER_EMAIL)


# ------------------------------------------------------------------ #
# Auth guard                                                          #
# ------------------------------------------------------------------ #

class TestAuthGuard:
    def test_signed_out_get_redirects_to_login_with_message(self, client):
        response = client.get(ADD_URL)
        assert_sign_in_redirect(client, response)

    @pytest.mark.parametrize("data", [
        valid_form(),
        valid_form(amount="abc"),
        {},
    ], ids=["valid", "invalid", "empty"])
    def test_signed_out_post_redirects_and_saves_nothing(self, client, data):
        before = expense_rows()
        response = client.post(ADD_URL, data=data)
        assert_sign_in_redirect(client, response)
        assert expense_rows() == before

    def test_signed_out_post_with_forged_user_id_saves_nothing(self, client):
        demo_id = db.get_user_by_email(DEMO_EMAIL)["id"]
        before = expense_rows()
        response = client.post(
            f"{ADD_URL}?user_id={demo_id}", data=valid_form(user_id=demo_id)
        )
        assert_sign_in_redirect(client, response)
        assert expense_rows() == before

    def test_post_after_logout_redirects_and_saves_nothing(self, signed_in):
        signed_in.post("/logout")
        before = expense_rows()
        response = signed_in.post(ADD_URL, data=valid_form())
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/login")
        assert expense_rows() == before

    def test_session_for_a_missing_user_cannot_save(self, client):
        with client.session_transaction() as session:
            session["user_id"] = 999999
        before = expense_rows()
        response = client.post(ADD_URL, data=valid_form())
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/login")
        assert expense_rows() == before

    @pytest.mark.parametrize("method", ["put", "patch", "delete"])
    def test_other_http_methods_are_not_allowed(self, signed_in, method):
        before = expense_rows()
        response = getattr(signed_in, method)(ADD_URL, data=valid_form())
        assert response.status_code == 405
        assert expense_rows() == before


# ------------------------------------------------------------------ #
# GET /expenses/add and templates                                     #
# ------------------------------------------------------------------ #

class TestForm:
    def test_page_extends_base_and_has_the_title(self, signed_in):
        page = get_page(signed_in, ADD_URL)
        assert page.find("title").text == "Add expense · Spendly"
        page.find("nav", class_="navbar")
        page.find("footer", class_="footer")

    def test_form_posts_to_the_add_expense_url(self, signed_in):
        form = expense_form(get_page(signed_in, ADD_URL))
        assert form.attrs.get("method", "").lower() == "post"
        assert form.attrs["action"] == ADD_URL

    def test_fields_have_the_specified_types_and_attributes(self, signed_in):
        page = get_page(signed_in, ADD_URL)
        amount = field(page, "amount")
        assert amount.attrs.get("type") == "text"
        assert amount.attrs.get("inputmode") == "decimal"
        assert field(page, "category").tag == "select"
        assert field(page, "date").attrs.get("type") == "date"
        description = field(page, "description")
        assert description.attrs.get("type") == "text"
        assert description.attrs.get("maxlength") == "200"

    def test_fields_are_labelled_and_description_is_marked_optional(
        self, signed_in
    ):
        page = get_page(signed_in, ADD_URL)
        for name in ("amount", "category", "date", "description"):
            assert label_for(page, field(page, name)).text, f"{name} label empty"
        assert "Amount (Rs)" in label_for(page, field(page, "amount")).text
        description = field(page, "description")
        group = next(
            node for node in description.ancestors() if "form-group" in node.classes
        )
        marker = f"{group.text} {description.attrs.get('placeholder', '')}"
        assert "optional" in marker.lower()

    def test_category_list_is_the_empty_choice_then_the_seven_categories(
        self, signed_in
    ):
        options = field(get_page(signed_in, ADD_URL), "category").find_all("option")
        assert options[0].attrs.get("value") == ""
        assert options[0].text == "Choose a category"
        assert [o.attrs.get("value", o.text) for o in options[1:]] == list(CATEGORIES)
        assert [o.text for o in options[1:]] == list(CATEGORIES)

    def test_form_starts_empty_with_the_date_set_to_today(self, signed_in):
        before = date.today().isoformat()
        page = get_page(signed_in, ADD_URL)
        after = date.today().isoformat()
        values = form_values(page)
        # Two readings keep the test stable if it runs across midnight.
        assert values.pop("date") in {before, after}
        assert values == {"amount": "", "category": "", "description": ""}
        assert alerts(page) == []

    def test_save_button_and_cancel_link(self, signed_in):
        page = get_page(signed_in, ADD_URL)
        form = expense_form(page)
        button = form.find("button", class_="btn-submit")
        assert button.attrs.get("type", "submit") == "submit"
        assert button.text == "Save expense"
        cancel = [a for a in page.find_all("a") if a.text == "Cancel"]
        assert [a.attrs.get("href") for a in cancel] == [PROFILE_URL]

    def test_form_reuses_the_shared_form_classes(self, signed_in):
        page = get_page(signed_in, ADD_URL)
        for name in ("amount", "category", "date", "description"):
            control = field(page, name)
            assert "form-input" in control.classes, f"{name} lacks form-input"
            assert any("form-group" in n.classes for n in control.ancestors()), (
                f"{name} is not inside a form-group"
            )

    def test_error_is_an_alert_shown_above_the_form(self, signed_in):
        before = expense_rows()
        response = signed_in.post(ADD_URL, data=valid_form(amount="abc"))
        page = assert_rejected(response, FORMAT_MESSAGE, before)
        alert = page.find(role="alert")
        assert "auth-error" in alert.classes
        order = list(page.walk())
        first_field = field(page, "amount")
        assert order.index(alert) < order.index(first_field)

    @pytest.mark.parametrize("data", [None, valid_form(amount="abc")],
                             ids=["empty", "error"])
    def test_page_has_no_inline_styles_extra_scripts_or_dollars(
        self, signed_in, data
    ):
        if data is None:
            response = signed_in.get(ADD_URL)
        else:
            response = signed_in.post(ADD_URL, data=data)
        html = response.get_data(as_text=True)
        page = parse(html)
        assert page.find_all("style") == []
        assert [n.tag for n in page.walk() if "style" in n.attrs] == []
        assert [s.attrs.get("src") for s in page.find_all("script")] == [
            "/static/js/main.js"
        ]
        assert "$" not in html

    def test_page_links_its_stylesheet_which_uses_no_hex_colours(self, signed_in):
        page = get_page(signed_in, ADD_URL)
        hrefs = [link.attrs.get("href") for link in page.find_all("link")]
        assert "/static/css/expense-form.css" in hrefs
        response = signed_in.get("/static/css/expense-form.css")
        assert response.status_code == 200
        css = re.sub(r"/\*.*?\*/", "", response.get_data(as_text=True), flags=re.S)
        response.close()
        assert re.findall(r":[^;{}]*#[0-9a-fA-F]{3,8}\b", css) == []

    def test_form_action_and_cancel_link_follow_the_mount_prefix(self, signed_in):
        page = get_page(
            signed_in, ADD_URL, environ_overrides={"SCRIPT_NAME": "/mounted"}
        )
        assert expense_form(page).attrs["action"] == "/mounted/expenses/add"
        cancel = [a for a in page.find_all("a") if a.text == "Cancel"]
        assert [a.attrs.get("href") for a in cancel] == ["/mounted/profile"]

    def test_get_with_query_values_saves_nothing(self, signed_in):
        before = expense_rows()
        response = signed_in.get(ADD_URL, query_string=valid_form())
        assert response.status_code == 200
        assert expense_rows() == before


class TestProfileLink:
    def test_profile_header_has_an_add_expense_link(self, signed_in):
        page = get_page(signed_in, PROFILE_URL)
        links = [
            a for a in page.find("header").find_all("a") if a.text == "Add expense"
        ]
        assert [a.attrs.get("href") for a in links] == [ADD_URL]
        form_page = get_page(signed_in, links[0].attrs["href"])
        expense_form(form_page)

    def test_profile_link_follows_the_mount_prefix(self, signed_in):
        page = get_page(
            signed_in, PROFILE_URL, environ_overrides={"SCRIPT_NAME": "/mounted"}
        )
        links = [a for a in page.find_all("a") if a.text == "Add expense"]
        assert [a.attrs.get("href") for a in links] == ["/mounted/expenses/add"]


# ------------------------------------------------------------------ #
# Valid POST                                                          #
# ------------------------------------------------------------------ #

class TestValidPost:
    def test_saves_exactly_one_row_for_the_signed_in_user(
        self, signed_in, user_id
    ):
        before = expense_rows()
        assert_saved(signed_in.post(ADD_URL, data=valid_form()))
        after = expense_rows()
        assert after[:-1] == before, "Existing rows must be untouched"
        assert len(after) == len(before) + 1
        row = after[-1]
        assert row["user_id"] == user_id
        assert row["amount"] == 350.50
        assert row["category"] == "Food"
        assert row["date"] == "2026-03-15"
        assert row["description"] == "Chai"
        assert row["created_at"]

    def test_success_message_is_shown_once_on_the_profile(self, signed_in):
        response = signed_in.post(ADD_URL, data=valid_form(), follow_redirects=True)
        assert response.status_code == 200
        assert response.request.path == PROFILE_URL
        assert response.get_data(as_text=True).count(ADDED_MESSAGE) == 1

    def test_reloading_the_profile_does_not_save_again(self, signed_in, user_id):
        signed_in.post(ADD_URL, data=valid_form(), follow_redirects=True)
        first = get_page(signed_in, PROFILE_URL)
        second = get_page(signed_in, PROFILE_URL)
        assert len(rows_for(user_id)) == 1
        assert stats(first) == stats(second) == ["Rs 350.50", "1", "Food"]
        assert ADDED_MESSAGE not in second.text

    def test_two_separate_submissions_save_two_rows(self, signed_in, user_id):
        assert_saved(signed_in.post(ADD_URL, data=valid_form()))
        assert_saved(signed_in.post(ADD_URL, data=valid_form()))
        assert len(rows_for(user_id)) == 2

    @pytest.mark.parametrize("raw, stored", [
        ("0.01", 0.01),
        ("0.1", 0.1),
        ("1", 1.0),
        ("500", 500.0),
        ("350.5", 350.5),
        ("350.50", 350.5),
        ("007", 7.0),
        ("9999999.99", 9999999.99),
        ("10000000", 10000000.0),
        ("10000000.00", 10000000.0),
        (" \t350.50\n ", 350.5),
    ])
    def test_accepted_amounts_are_stored(self, signed_in, user_id, raw, stored):
        assert_saved(signed_in.post(ADD_URL, data=valid_form(amount=raw)))
        (row,) = rows_for(user_id)
        assert row["amount"] == stored

    @pytest.mark.parametrize("category", CATEGORIES)
    def test_every_listed_category_is_accepted(self, signed_in, user_id, category):
        assert_saved(signed_in.post(ADD_URL, data=valid_form(category=category)))
        (row,) = rows_for(user_id)
        assert row["category"] == category

    @pytest.mark.parametrize("raw, stored", [
        ("2026-03-15", "2026-03-15"),
        ("2028-02-29", "2028-02-29"),
        ("1999-12-31", "1999-12-31"),
        ("2099-12-31", "2099-12-31"),
        ("9999-12-31", "9999-12-31"),
        (" 2026-01-05\n", "2026-01-05"),
    ])
    def test_real_past_and_future_dates_are_stored(
        self, signed_in, user_id, raw, stored
    ):
        assert_saved(signed_in.post(ADD_URL, data=valid_form(date=raw)))
        (row,) = rows_for(user_id)
        assert row["date"] == stored

    @pytest.mark.parametrize("raw, stored", [
        ("a", "a"),
        ("  Chai with friends \t", "Chai with friends"),
        ("a" * 200, "a" * 200),
        ("  " + "b" * 200 + "  ", "b" * 200),
        ("چ" * 200, "چ" * 200),
    ], ids=["one", "stripped", "200", "200-after-strip", "200-non-ascii"])
    def test_accepted_descriptions_are_stored_stripped(
        self, signed_in, user_id, raw, stored
    ):
        assert_saved(signed_in.post(ADD_URL, data=valid_form(description=raw)))
        (row,) = rows_for(user_id)
        assert row["description"] == stored

    @pytest.mark.parametrize("description", [None, "", "   ", " \t\n "],
                             ids=["omitted", "empty", "spaces", "whitespace"])
    def test_blank_description_is_stored_as_null_and_listed_as_a_dash(
        self, signed_in, user_id, description
    ):
        data = valid_form()
        if description is None:
            del data["description"]
        else:
            data["description"] = description
        assert_saved(signed_in.post(ADD_URL, data=data))
        (row,) = rows_for(user_id)
        assert row["description"] is None
        assert descriptions(get_page(signed_in, PROFILE_URL)) == ["—"]


# ------------------------------------------------------------------ #
# Invalid POST                                                        #
# ------------------------------------------------------------------ #

class TestValidation:
    @pytest.mark.parametrize("amount", BAD_AMOUNTS)
    def test_badly_formed_amount_is_rejected(self, signed_in, amount):
        before = expense_rows()
        response = signed_in.post(ADD_URL, data=valid_form(amount=amount))
        assert_rejected(response, FORMAT_MESSAGE, before)

    @pytest.mark.parametrize("amount", ["0", "0.0", "0.00", "000", " 0 "])
    def test_zero_amount_is_rejected(self, signed_in, amount):
        before = expense_rows()
        response = signed_in.post(ADD_URL, data=valid_form(amount=amount))
        assert_rejected(response, ZERO_MESSAGE, before)

    @pytest.mark.parametrize("amount", [
        "10000000.01", "10000000.1", "10000001", "99999999999", "9" * 500,
    ], ids=["one-paisa-over", "ten-paisa-over", "one-rupee-over", "large", "huge"])
    def test_amount_over_the_limit_is_rejected(self, signed_in, amount):
        before = expense_rows()
        response = signed_in.post(ADD_URL, data=valid_form(amount=amount))
        assert_rejected(response, MAX_MESSAGE, before)

    @pytest.mark.parametrize("category", BAD_CATEGORIES)
    def test_category_outside_the_list_is_rejected(self, signed_in, category):
        before = expense_rows()
        response = signed_in.post(ADD_URL, data=valid_form(category=category))
        assert_rejected(response, CATEGORY_MESSAGE, before)

    @pytest.mark.parametrize("value", BAD_DATES)
    def test_invalid_date_is_rejected(self, signed_in, value):
        before = expense_rows()
        response = signed_in.post(ADD_URL, data=valid_form(date=value))
        assert_rejected(response, DATE_MESSAGE, before)

    @pytest.mark.parametrize("length", [201, 5000])
    def test_description_over_200_characters_is_rejected(self, signed_in, length):
        before = expense_rows()
        response = signed_in.post(
            ADD_URL, data=valid_form(description="a" * length)
        )
        page = assert_rejected(response, DESCRIPTION_MESSAGE, before)
        assert form_values(page)["description"] == "a" * length

    @pytest.mark.parametrize("missing, message", [
        ("amount", FORMAT_MESSAGE),
        ("category", CATEGORY_MESSAGE),
        ("date", DATE_MESSAGE),
    ])
    def test_missing_required_field_is_rejected(self, signed_in, missing, message):
        data = valid_form()
        del data[missing]
        before = expense_rows()
        assert_rejected(signed_in.post(ADD_URL, data=data), message, before)

    def test_empty_submission_reports_the_amount(self, signed_in):
        before = expense_rows()
        assert_rejected(signed_in.post(ADD_URL, data={}), FORMAT_MESSAGE, before)

    @pytest.mark.parametrize("overrides, message", [
        ({"amount": "abc"}, FORMAT_MESSAGE),
        ({"amount": "0"}, ZERO_MESSAGE),
        ({"amount": "10000000.01"}, MAX_MESSAGE),
        ({}, CATEGORY_MESSAGE),
        ({"category": "Food"}, DATE_MESSAGE),
        ({"category": "Food", "date": "2026-03-15"}, DESCRIPTION_MESSAGE),
    ], ids=["format", "zero", "max", "category", "date", "description"])
    def test_only_the_first_error_in_field_order_is_shown(
        self, signed_in, overrides, message
    ):
        data = {
            "amount": "5", "category": "Travel", "date": "2026-02-30",
            "description": "a" * 201,
        }
        data.update(overrides)
        before = expense_rows()
        assert_rejected(signed_in.post(ADD_URL, data=data), message, before)

    @pytest.mark.parametrize("amount, message", [
        ("0", ZERO_MESSAGE),
        ("-5", FORMAT_MESSAGE),
        ("abc", FORMAT_MESSAGE),
        ("12.345", FORMAT_MESSAGE),
        ("10000000.01", MAX_MESSAGE),
    ])
    def test_bad_amount_keeps_all_submitted_values(self, signed_in, amount, message):
        data = valid_form(amount=amount, category="Health", date="2026-04-02",
                          description="Pharmacy")
        before = expense_rows()
        response = signed_in.post(ADD_URL, data=data)
        page = assert_rejected(response, message, before)
        assert form_values(page) == data

    @pytest.mark.parametrize("name, value, message", [
        ("category", "", CATEGORY_MESSAGE),
        ("date", "", DATE_MESSAGE),
        ("date", "2026-02-30", DATE_MESSAGE),
        ("date", "20260101", DATE_MESSAGE),
    ])
    def test_other_errors_keep_the_submitted_values(
        self, signed_in, name, value, message
    ):
        data = valid_form(category="Bills", date="2026-04-02")
        data[name] = value
        before = expense_rows()
        response = signed_in.post(ADD_URL, data=data)
        page = assert_rejected(response, message, before)
        assert form_values(page) == data

    @pytest.mark.parametrize("name, message", [
        ("amount", FORMAT_MESSAGE),
        ("date", DATE_MESSAGE),
        ("description", FORMAT_MESSAGE),
    ])
    def test_submitted_markup_is_kept_and_escaped(self, signed_in, name, message):
        payload = '"><script>alert(1)</script>'
        data = valid_form(**{name: payload})
        if name == "description":
            data["amount"] = "abc"
        before = expense_rows()
        response = signed_in.post(ADD_URL, data=data)
        assert "<script>alert" not in response.get_data(as_text=True)
        page = assert_rejected(response, message, before)
        assert form_values(page)[name] == payload

    def test_markup_in_the_category_is_not_reflected_unescaped(self, signed_in):
        payload = '"><script>alert(1)</script>'
        before = expense_rows()
        response = signed_in.post(ADD_URL, data=valid_form(category=payload))
        assert "<script>alert" not in response.get_data(as_text=True)
        assert_rejected(response, CATEGORY_MESSAGE, before)

    def test_corrected_resubmission_saves_one_row(self, signed_in, user_id):
        response = signed_in.post(ADD_URL, data=valid_form(amount="abc"))
        assert response.status_code == 400
        assert_saved(signed_in.post(ADD_URL, data=valid_form()))
        assert len(rows_for(user_id)) == 1


# ------------------------------------------------------------------ #
# Security and ownership                                              #
# ------------------------------------------------------------------ #

class TestSecurity:
    @pytest.mark.parametrize("payload", [
        "'); DROP TABLE expenses;--",
        "x', 'y'); DELETE FROM users;--",
        "' OR '1'='1",
    ])
    def test_sql_injection_description_is_stored_as_plain_text(
        self, signed_in, user_id, payload
    ):
        before = expense_rows()
        assert_saved(signed_in.post(ADD_URL, data=valid_form(description=payload)))
        after = expense_rows()
        assert after[:-1] == before
        assert after[-1]["description"] == payload
        assert after[-1]["user_id"] == user_id
        assert db.get_user_by_email(DEMO_EMAIL) is not None
        assert descriptions(get_page(signed_in, PROFILE_URL)) == [payload]

    def test_saved_markup_is_stored_raw_and_escaped_on_the_profile(
        self, signed_in, user_id
    ):
        payload = "<script>alert(1)</script>"
        assert_saved(signed_in.post(ADD_URL, data=valid_form(description=payload)))
        (row,) = rows_for(user_id)
        assert row["description"] == payload
        response = signed_in.get(PROFILE_URL)
        html = response.get_data(as_text=True)
        assert payload not in html
        assert descriptions(parse(html)) == [payload]

    @pytest.mark.parametrize("where", ["form", "query"])
    def test_forged_user_id_is_ignored(self, signed_in, user_id, where):
        demo_id = db.get_user_by_email(DEMO_EMAIL)["id"]
        demo_before = rows_for(demo_id)
        data = valid_form()
        url = ADD_URL
        if where == "form":
            data.update(user_id=str(demo_id), id=str(demo_id), email=DEMO_EMAIL)
        else:
            url = f"{ADD_URL}?user_id={demo_id}&id={demo_id}"
        assert_saved(signed_in.post(url, data=data))
        assert len(rows_for(user_id)) == 1
        assert rows_for(demo_id) == demo_before

    def test_another_user_never_sees_the_new_expense(self, app, signed_in):
        other_id = db.create_user("Bilal Ahmed", OTHER_EMAIL, PASSWORD)
        assert_saved(signed_in.post(
            ADD_URL, data=valid_form(description="Private chai")
        ))
        other = sign_in(app.test_client(), OTHER_EMAIL)
        for url in (
            PROFILE_URL,
            f"{PROFILE_URL}?start_date=2026-03-15&end_date=2026-03-15",
        ):
            page = get_page(other, url)
            assert "Private chai" not in page.text
            assert stats(page) == ["Rs 0.00", "0", "—"]
        assert rows_for(other_id) == []


# ------------------------------------------------------------------ #
# Effect on the profile page                                          #
# ------------------------------------------------------------------ #

class TestProfileAfterAdding:
    def test_saving_today_raises_total_and_count_and_shares_sum_to_100(
        self, signed_in, user_id, add_expense
    ):
        add_expense(user_id, 100, "Bills", "2026-01-10", "Gas bill")
        add_expense(user_id, 200, "Health", "2026-01-11", "Checkup")
        assert stats(get_page(signed_in, PROFILE_URL))[:2] == ["Rs 300.00", "2"]
        today = date.today().isoformat()
        assert_saved(signed_in.post(ADD_URL, data=valid_form(date=today)))
        page = get_page(signed_in, PROFILE_URL)
        assert stats(page) == ["Rs 650.50", "3", "Food"]
        assert sum(shares(page)) == 100
        (row,) = [r for r in transaction_rows(page) if r[1] == "Chai"]
        assert row[2:] == ["Food", "Rs 350.50"]

    def test_first_expense_fills_an_empty_profile(self, signed_in):
        assert stats(get_page(signed_in, PROFILE_URL)) == ["Rs 0.00", "0", "—"]
        assert_saved(signed_in.post(ADD_URL, data=valid_form()))
        page = get_page(signed_in, PROFILE_URL)
        assert stats(page) == ["Rs 350.50", "1", "Food"]
        assert transaction_rows(page) == [
            ["15 Mar 2026", "Chai", "Food", "Rs 350.50"]
        ]
        categories = page.find_all(class_="profile-category-name")
        assert [node.text for node in categories] == ["Food"]
        assert shares(page) == [100]

    def test_largest_amount_is_shown_in_pkr(self, signed_in):
        assert_saved(signed_in.post(ADD_URL, data=valid_form(amount="10000000.00")))
        response = signed_in.get(PROFILE_URL)
        html = response.get_data(as_text=True)
        assert stats(parse(html))[0] == "Rs 10,000,000.00"
        assert "$" not in html

    def test_expense_among_the_ten_newest_is_listed(
        self, signed_in, user_id, add_expense
    ):
        for day in range(1, 13):
            add_expense(user_id, 10, "Food", f"2026-03-{day:02d}", f"Tea {day}")
        assert_saved(signed_in.post(
            ADD_URL, data=valid_form(date="2026-03-20", description="Newest")
        ))
        listed = descriptions(get_page(signed_in, PROFILE_URL))
        assert len(listed) == 10
        assert listed[0] == "Newest"

    def test_older_expense_counts_and_appears_in_a_covering_date_filter(
        self, signed_in, user_id, add_expense
    ):
        for day in range(1, 13):
            add_expense(user_id, 10, "Food", f"2026-03-{day:02d}", f"Tea {day}")
        assert_saved(signed_in.post(
            ADD_URL, data=valid_form(date="2025-01-15", description="Old one")
        ))
        page = get_page(signed_in, PROFILE_URL)
        assert "Old one" not in descriptions(page)
        assert stats(page)[:2] == ["Rs 470.50", "13"]
        filtered = get_page(
            signed_in,
            f"{PROFILE_URL}?start_date=2025-01-15&end_date=2025-01-15",
        )
        assert descriptions(filtered) == ["Old one"]
        assert stats(filtered) == ["Rs 350.50", "1", "Food"]

    def test_future_expense_appears_in_a_covering_date_filter(self, signed_in):
        assert_saved(signed_in.post(ADD_URL, data=valid_form(date="2099-06-01")))
        page = get_page(signed_in, f"{PROFILE_URL}?start_date=2099-01-01")
        assert descriptions(page) == ["Chai"]


# ------------------------------------------------------------------ #
# database/db.py                                                      #
# ------------------------------------------------------------------ #

class TestDatabaseHelpers:
    def test_expense_categories_is_the_ordered_tuple(self):
        assert db.EXPENSE_CATEGORIES == CATEGORIES
        assert isinstance(db.EXPENSE_CATEGORIES, tuple)

    def test_create_expense_commits_one_row_and_returns_its_id(self, user_id):
        before = expense_rows()
        new_id = db.create_expense(user_id, 350.5, "Food", "2026-03-15", "Chai")
        after = expense_rows()
        assert after[:-1] == before
        row = after[-1]
        assert row["id"] == new_id
        assert (
            row["user_id"], row["amount"], row["category"], row["date"],
            row["description"],
        ) == (user_id, 350.5, "Food", "2026-03-15", "Chai")

    def test_create_expense_description_defaults_to_null(self, user_id):
        new_id = db.create_expense(user_id, 10, "Other", "2026-03-15")
        (row,) = rows_for(user_id)
        assert row["id"] == new_id
        assert row["description"] is None

    def test_create_expense_returns_a_distinct_id_each_time(self, user_id):
        first = db.create_expense(user_id, 10, "Food", "2026-03-15")
        second = db.create_expense(user_id, 10, "Food", "2026-03-15")
        assert [row["id"] for row in rows_for(user_id)] == [first, second]

    def test_create_expense_binds_values_as_parameters(self, user_id):
        payload = "'); DROP TABLE expenses;--"
        before = expense_rows()
        db.create_expense(user_id, 10, payload, payload, payload)
        after = expense_rows()
        assert after[:-1] == before
        assert (
            after[-1]["category"], after[-1]["date"], after[-1]["description"]
        ) == (payload, payload, payload)

    def test_create_expense_closes_its_connection(self, user_id, monkeypatch):
        opened = []
        real_get_db = db.get_db

        def tracking_get_db():
            conn = real_get_db()
            opened.append(conn)
            return conn

        monkeypatch.setattr(db, "get_db", tracking_get_db)
        db.create_expense(user_id, 10, "Food", "2026-03-15")
        assert len(opened) == 1
        # sqlite3 raises this only once a connection has been closed.
        with pytest.raises(sqlite3.ProgrammingError):
            opened[0].execute("SELECT 1")

    def test_create_expense_for_an_unknown_user_is_refused(self, app):
        before = expense_rows()
        with pytest.raises(sqlite3.IntegrityError):
            db.create_expense(999999, 10, "Food", "2026-03-15")
        assert expense_rows() == before


# ------------------------------------------------------------------ #
# validate_expense (returns (amount_value, error))                    #
# ------------------------------------------------------------------ #

class TestValidateExpense:
    @pytest.mark.parametrize("amount, value", [
        ("0.01", 0.01), ("500", 500), ("350.50", 350.5),
        ("10000000.00", 10000000),
    ])
    def test_valid_input_returns_the_amount_and_no_error(self, amount, value):
        result = validate_expense(amount, "Food", "2026-03-15", "")
        assert result == (value, None)

    @pytest.mark.parametrize("args, message", [
        (("nan", "Food", "2026-03-15", ""), FORMAT_MESSAGE),
        (("inf", "Food", "2026-03-15", ""), FORMAT_MESSAGE),
        (("1e3", "Food", "2026-03-15", ""), FORMAT_MESSAGE),
        (("0", "Food", "2026-03-15", ""), ZERO_MESSAGE),
        (("10000000.01", "Food", "2026-03-15", ""), MAX_MESSAGE),
        (("5", "Travel", "2026-03-15", ""), CATEGORY_MESSAGE),
        (("5", "Food", "2026-02-30", ""), DATE_MESSAGE),
        (("5", "Food", "2026-03-15", "a" * 201), DESCRIPTION_MESSAGE),
    ])
    def test_invalid_input_returns_the_message_and_no_amount(self, args, message):
        assert validate_expense(*args) == (None, message)


class TestCreationLimit:
    @pytest.fixture(autouse=True)
    def small_limit(self, app, monkeypatch):
        monkeypatch.setattr(db, "EXPENSE_HOURLY_LIMIT", 2)

    @staticmethod
    def new_user(email):
        return db.create_user("Limit User", email, PASSWORD)

    def test_limit_refuses_further_rows_for_that_user_only(self):
        first = self.new_user("limit-one@example.com")
        second = self.new_user("limit-two@example.com")
        for _ in range(2):
            db.create_expense(first, 10, "Food", "2026-03-15")
        with pytest.raises(db.ExpenseLimitError):
            db.create_expense(first, 10, "Food", "2026-03-15")
        assert db.get_summary_stats(first)["transaction_count"] == 2
        db.create_expense(second, 10, "Food", "2026-03-15")

    def test_rows_older_than_an_hour_do_not_count(self):
        user_id = self.new_user("limit-old@example.com")
        for _ in range(2):
            db.create_expense(user_id, 10, "Food", "2026-03-15")
        conn = db.get_db()
        try:
            conn.execute(
                "UPDATE expenses SET created_at = datetime('now', '-61 minutes')"
                " WHERE user_id = ?",
                (user_id,),
            )
            conn.commit()
        finally:
            conn.close()
        db.create_expense(user_id, 10, "Food", "2026-03-15")

    def test_route_returns_429_and_keeps_the_values(self, client):
        user_id = self.new_user("limit-web@example.com")
        client.post(
            "/login",
            data={"email": "limit-web@example.com", "password": PASSWORD},
        )
        data = {
            "amount": "10",
            "category": "Food",
            "date": "2026-03-15",
            "description": "Chai",
        }
        for _ in range(2):
            assert client.post(ADD_URL, data=data).status_code == 302
        response = client.post(ADD_URL, data=data)
        page = response.get_data(as_text=True)
        assert response.status_code == 429
        assert response.headers["Retry-After"] == "3600"
        assert "Too many expenses added in the last hour." in page
        assert 'value="Chai"' in page
        assert db.get_summary_stats(user_id)["transaction_count"] == 2
