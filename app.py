import os
import re
import secrets
from datetime import date, datetime
from functools import wraps

from flask import (
    Flask,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from database import db
from database.db import (
    EXPENSE_CATEGORIES,
    EmailAlreadyRegisteredError,
    ExpenseLimitError,
    authenticate_user,
    create_expense,
    create_user,
    get_db,
    get_expense,
    get_user_by_email,
    get_user_by_id,
    init_db,
    seed_db,
    update_expense,
)

app = Flask(__name__)
# The fallback exists only so local development works without setup;
# any shared or deployed instance must set SECRET_KEY.
app.secret_key = os.environ.get("SECRET_KEY", "dev-only-insecure-key")
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    CSRF_ENABLED=True,
)

with app.app_context():
    init_db()
    seed_db()

NAME_MAX_LENGTH = 100
EMAIL_MAX_LENGTH = 254
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128
DUPLICATE_EMAIL_MESSAGE = "An account with this email already exists."
LOGIN_ERROR_MESSAGE = "Invalid email or password."
SIGN_IN_REQUIRED_MESSAGE = "Please sign in to continue."
DATE_FORMAT_MESSAGE = "Please enter dates as YYYY-MM-DD."
DATE_ORDER_MESSAGE = "Start date must be on or before end date."
# [0-9] rather than \d, which also matches non-ASCII digits.
DATE_SHAPE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
CSRF_ERROR_MESSAGE = "This form has expired. Reload the page and try again."
CSRF_SAFE_METHODS = ("GET", "HEAD", "OPTIONS")

# Add expense
AMOUNT_MAX = 10_000_000
DESCRIPTION_MAX_LENGTH = 200
AMOUNT_SHAPE = re.compile(r"[0-9]+(?:\.[0-9]{1,2})?")
AMOUNT_FORMAT_MESSAGE = "Please enter a valid amount, for example 350 or 350.50."
AMOUNT_ZERO_MESSAGE = "Amount must be greater than zero."
AMOUNT_MAX_MESSAGE = f"Amount must be at most Rs {AMOUNT_MAX:,.2f}."
CATEGORY_MESSAGE = "Please choose a category."
EXPENSE_DATE_MESSAGE = "Please enter the date as YYYY-MM-DD."
DESCRIPTION_LENGTH_MESSAGE = (
    f"Description must be at most {DESCRIPTION_MAX_LENGTH} characters."
)
EXPENSE_LIMIT_MESSAGE = (
    "Too many expenses added in the last hour. Please try again later."
)
EXPENSE_LIMIT_RETRY_SECONDS = 3600


# ===== BEGIN SECTION 1: transaction history =====
def profile_transactions(user_id, start_date=None, end_date=None):
    """Return the user's recent transactions for the profile page."""
    return db.get_recent_transactions(
        user_id, start_date=start_date, end_date=end_date
    )
# ===== END SECTION 1: transaction history =====


# ===== BEGIN SECTION 2: summary stats =====
def profile_summary(user_id, start_date=None, end_date=None):
    """Return the summary stats shown on the user's profile page."""
    return db.get_summary_stats(
        user_id, start_date=start_date, end_date=end_date
    )
# ===== END SECTION 2: summary stats =====


# ===== BEGIN SECTION 3: category breakdown =====
def profile_categories(user_id, start_date=None, end_date=None):
    """Return the user's category breakdown for the profile page."""
    return db.get_category_breakdown(
        user_id, start_date=start_date, end_date=end_date
    )
# ===== END SECTION 3: category breakdown =====


def validate_registration(name, email, password):
    """Return the first validation error message, or None if input is valid.

    Expects name and email already stripped and email already lowercased.
    """
    if not name:
        return "Please enter your name."
    if len(name) > NAME_MAX_LENGTH:
        return f"Name must be at most {NAME_MAX_LENGTH} characters."

    local, _, domain = email.partition("@")
    if not local or not domain:
        return "Please enter a valid email address."
    if len(email) > EMAIL_MAX_LENGTH:
        return f"Email must be at most {EMAIL_MAX_LENGTH} characters."

    if len(password) < PASSWORD_MIN_LENGTH:
        return f"Password must be at least {PASSWORD_MIN_LENGTH} characters."
    if len(password) > PASSWORD_MAX_LENGTH:
        return f"Password must be at most {PASSWORD_MAX_LENGTH} characters."

    return None


def _is_iso_date(value):
    """True only for a real calendar date written exactly as YYYY-MM-DD."""
    # fromisoformat alone also accepts forms such as 20260101.
    if not DATE_SHAPE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def validate_date_range(raw_start, raw_end):
    """Return (start, end, error) for the profile date filter.

    A blank or invalid field comes back as None. A valid one is returned even
    alongside an error so the form can keep it; apply the dates only when
    error is None.
    """
    raw_start = (raw_start or "").strip()
    raw_end = (raw_end or "").strip()
    start = raw_start if _is_iso_date(raw_start) else None
    end = raw_end if _is_iso_date(raw_end) else None

    if (raw_start and start is None) or (raw_end and end is None):
        return start, end, DATE_FORMAT_MESSAGE
    if start and end and start > end:
        return start, end, DATE_ORDER_MESSAGE
    return start, end, None


def validate_expense(amount, category, expense_date, description):
    """Return (amount_value, error) for the add-expense form.

    Expects amount, expense_date and description already stripped.
    amount_value is None whenever there is an error.
    """
    # Shape first: float() alone accepts nan, inf and 1e3.
    if not AMOUNT_SHAPE.fullmatch(amount):
        return None, AMOUNT_FORMAT_MESSAGE
    value = float(amount)
    if value <= 0:
        return None, AMOUNT_ZERO_MESSAGE
    if value > AMOUNT_MAX:
        return None, AMOUNT_MAX_MESSAGE
    if category not in EXPENSE_CATEGORIES:
        return None, CATEGORY_MESSAGE
    if not _is_iso_date(expense_date):
        return None, EXPENSE_DATE_MESSAGE
    if len(description) > DESCRIPTION_MAX_LENGTH:
        return None, DESCRIPTION_LENGTH_MESSAGE
    return value, None


def _parse_date(value):
    """Parse the leading YYYY-MM-DD of a stored date, or return None."""
    try:
        return datetime.strptime(value[:10], "%Y-%m-%d")
    except (TypeError, ValueError):
        return None


@app.template_filter("short_date")
def short_date(value):
    """'2026-11-02' -> '02 Nov 2026'; '' if unparseable."""
    parsed = _parse_date(value)
    return parsed.strftime("%d %b %Y") if parsed else ""


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            flash(SIGN_IN_REQUIRED_MESSAGE, "error")
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    wrapped.requires_login = True
    return wrapped


@app.before_request
def load_current_user():
    g.user = None
    if request.endpoint == "static":
        return
    user_id = session.get("user_id")
    if user_id is None:
        return
    g.user = get_user_by_id(user_id)
    if g.user is None:
        session.clear()


def csrf_token():
    """Return this session's CSRF token, creating it on first use."""
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(32)
    return session["csrf_token"]


app.jinja_env.globals["csrf_token"] = csrf_token


@app.before_request
def check_csrf_token():
    if not app.config["CSRF_ENABLED"] or request.method in CSRF_SAFE_METHODS:
        return
    view = app.view_functions.get(request.endpoint)
    if view is None:
        return  # Let Flask answer 404 or 405.
    if g.user is None and getattr(view, "requires_login", False):
        return  # login_required redirects without running the view.
    expected = session.get("csrf_token", "")
    sent = request.form.get("csrf_token", "")
    if not expected or not secrets.compare_digest(sent.encode(), expected.encode()):
        abort(400, CSRF_ERROR_MESSAGE)


# ------------------------------------------------------------------ #
# Routes                                                              #
# ------------------------------------------------------------------ #

@app.route("/")
def landing():
    return render_template("landing.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if g.user is not None:
        return redirect(url_for("profile"))

    if request.method == "GET":
        return render_template("register.html")

    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")

    error = validate_registration(name, email, password)
    if error is None and get_user_by_email(email) is not None:
        error = DUPLICATE_EMAIL_MESSAGE

    if error is None:
        try:
            create_user(name, email, password)
        except EmailAlreadyRegisteredError:
            error = DUPLICATE_EMAIL_MESSAGE

    if error is not None:
        return (
            render_template("register.html", error=error, name=name, email=email),
            400,
        )

    flash("Account created. Please sign in.", "success")
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user is not None:
        return redirect(url_for("profile"))

    if request.method == "GET":
        return render_template("login.html")

    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")

    user = authenticate_user(email, password) if email and password else None
    if user is None:
        return (
            render_template("login.html", error=LOGIN_ERROR_MESSAGE, email=email),
            401,
        )

    session.clear()
    session["user_id"] = user["id"]
    return redirect(url_for("profile"))


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have been signed out.", "success")
    return redirect(url_for("login"))


@app.route("/terms")
def terms():
    return render_template("terms.html")


@app.route("/privacy")
def privacy():
    return render_template("privacy.html")


@app.route("/profile")
@login_required
def profile():
    user_id = g.user["id"]
    start, end, error = validate_date_range(
        request.args.get("start_date"), request.args.get("end_date")
    )
    applied_range = (None, None) if error else (start, end)
    page = render_template(
        "profile.html",
        user=db.get_profile_user(user_id),
        summary=profile_summary(user_id, *applied_range),
        transactions=profile_transactions(user_id, *applied_range),
        categories=profile_categories(user_id, *applied_range),
        start_date=start or "",
        end_date=end or "",
        error=error,
        filter_applied=any(applied_range),
    )
    return page, (400 if error else 200)


@app.route("/analytics")
@login_required
def analytics():
    return render_template("analytics.html")


EXPENSE_FORM_TEXT = {
    "add": {
        "title": "Add expense",
        "subtitle": "Record what you spent",
        "submit": "Save expense",
    },
    "edit": {
        "title": "Edit expense",
        "subtitle": "Update the details of this expense",
        "submit": "Save changes",
    },
}


def render_expense_form(mode="add", form_action=None, **values):
    return render_template(
        "add_expense.html",
        form_text=EXPENSE_FORM_TEXT[mode],
        form_action=form_action or url_for("add_expense"),
        categories=EXPENSE_CATEGORIES,
        description_max_length=DESCRIPTION_MAX_LENGTH,
        **values,
    )


@app.route("/expenses/add", methods=["GET", "POST"])
@login_required
def add_expense():
    if request.method == "GET":
        return render_expense_form(expense_date=date.today().isoformat())

    amount = request.form.get("amount", "").strip()
    category = request.form.get("category", "")
    expense_date = request.form.get("date", "").strip()
    description = request.form.get("description", "").strip()
    submitted = {
        "amount": amount,
        "category": category,
        "expense_date": expense_date,
        "description": description,
    }

    amount_value, error = validate_expense(
        amount, category, expense_date, description
    )
    if error is not None:
        return render_expense_form(error=error, **submitted), 400

    try:
        create_expense(
            g.user["id"], amount_value, category, expense_date, description or None
        )
    except ExpenseLimitError:
        page = render_expense_form(error=EXPENSE_LIMIT_MESSAGE, **submitted)
        return page, 429, {"Retry-After": str(EXPENSE_LIMIT_RETRY_SECONDS)}

    flash("Expense added.", "success")
    return redirect(url_for("profile"))


@app.route("/expenses/<int:id>/edit", methods=["GET", "POST"])
@login_required
def edit_expense(id):
    user_id = g.user["id"]
    # Missing and other users' expenses look identical, so ids can't be probed.
    expense = get_expense(user_id, id)
    if expense is None:
        abort(404)
    form_action = url_for("edit_expense", id=id)

    if request.method == "GET":
        return render_expense_form(
            mode="edit",
            form_action=form_action,
            amount=f"{expense['amount']:.2f}",
            category=expense["category"],
            expense_date=expense["date"],
            description=expense["description"] or "",
        )

    amount = request.form.get("amount", "").strip()
    category = request.form.get("category", "")
    expense_date = request.form.get("date", "").strip()
    description = request.form.get("description", "").strip()

    amount_value, error = validate_expense(
        amount, category, expense_date, description
    )
    if error is not None:
        page = render_expense_form(
            mode="edit",
            form_action=form_action,
            error=error,
            amount=amount,
            category=category,
            expense_date=expense_date,
            description=description,
        )
        return page, 400

    if not update_expense(
        user_id, id, amount_value, category, expense_date, description or None
    ):
        abort(404)  # Removed between the lookup and the update.

    flash("Expense updated.", "success")
    return redirect(url_for("profile"))


@app.route("/expenses/<int:id>/delete", methods=["GET", "POST"])
@login_required
def delete_expense(id):
    user_id = g.user["id"]
    expense = get_expense(user_id, id)
    if expense is None:
        abort(404)

    # Only POST deletes. HEAD also reaches this view and skips the CSRF check.
    if request.method != "POST":
        return render_template("delete_expense.html", expense=expense)

    if not db.delete_expense(user_id, id):
        abort(404)  # Removed between the lookup and the delete.

    flash("Expense deleted.", "success")
    return redirect(url_for("profile"))


if __name__ == "__main__":
    app.run(debug=True, port=5001)
