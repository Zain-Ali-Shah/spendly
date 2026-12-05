import os
import re
from datetime import date, datetime
from functools import wraps

from flask import (
    Flask,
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
    EmailAlreadyRegisteredError,
    authenticate_user,
    create_user,
    get_db,
    get_user_by_email,
    get_user_by_id,
    init_db,
    seed_db,
)

app = Flask(__name__)
# The fallback exists only so local development works without setup;
# any shared or deployed instance must set SECRET_KEY.
app.secret_key = os.environ.get("SECRET_KEY", "dev-only-insecure-key")
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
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


# ------------------------------------------------------------------ #
# Placeholder routes — students will implement these                  #
# ------------------------------------------------------------------ #

@app.route("/expenses/add")
def add_expense():
    return "Add expense — coming in Step 7"


@app.route("/expenses/<int:id>/edit")
def edit_expense(id):
    return "Edit expense — coming in Step 8"


@app.route("/expenses/<int:id>/delete")
def delete_expense(id):
    return "Delete expense — coming in Step 9"


if __name__ == "__main__":
    app.run(debug=True, port=5001)
