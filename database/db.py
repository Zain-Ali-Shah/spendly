import os
import secrets
import sqlite3
from datetime import date, datetime

from werkzeug.security import check_password_hash, generate_password_hash

DB_PATH = os.environ.get(
    "SPENDLY_DB_PATH",
    os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "expense_tracker.db",
    ),
)

EXPENSE_CATEGORIES = (
    "Food",
    "Transport",
    "Bills",
    "Health",
    "Entertainment",
    "Shopping",
    "Other",
)

# Stops a script from growing the database without limit.
EXPENSE_HOURLY_LIMIT = 100

# Checked against when an email is unknown, so a failed login takes about as
# long as a wrong password and response time doesn't reveal registered emails.
_DUMMY_PASSWORD_HASH = generate_password_hash(secrets.token_hex(16))


class EmailAlreadyRegisteredError(Exception):
    """Raised when a user tries to register with an email already in use."""


class ExpenseLimitError(Exception):
    """Raised when a user has added too many expenses in the last hour."""


def get_db():
    """Return a SQLite connection with row access by name and FKs enforced."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    """Create all tables if they do not already exist."""
    conn = get_db()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                name          TEXT NOT NULL,
                email         TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                created_at    TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS expenses (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL,
                amount      REAL NOT NULL,
                category    TEXT NOT NULL,
                date        TEXT NOT NULL,
                description TEXT,
                created_at  TEXT DEFAULT (datetime('now')),
                FOREIGN KEY (user_id) REFERENCES users (id)
            );
            """
        )
        conn.commit()
    finally:
        conn.close()


def get_user_by_email(email):
    """Return the user row for an already-normalised email, or None."""
    conn = get_db()
    try:
        return conn.execute(
            "SELECT * FROM users WHERE email = ?", (email,)
        ).fetchone()
    finally:
        conn.close()


def get_user_by_id(user_id):
    """Return the user row for the given id, or None."""
    conn = get_db()
    try:
        return conn.execute(
            "SELECT * FROM users WHERE id = ?", (user_id,)
        ).fetchone()
    finally:
        conn.close()


def _month_year(value):
    """'2026-11-26 10:15:00' -> 'November 2026'; '' if unparseable."""
    try:
        return datetime.strptime(value[:10], "%Y-%m-%d").strftime("%B %Y")
    except (TypeError, ValueError):
        return ""


def get_profile_user(user_id):
    """Return the user's name, email and member_since, or None."""
    user = get_user_by_id(user_id)
    if user is None:
        return None
    return {
        "name": user["name"],
        "email": user["email"],
        "member_since": _month_year(user["created_at"]),
    }


def _category_totals(user_id, start_date=None, end_date=None):
    """Rows of name, entries, paisa for one user: largest first, ties by name.

    Dates are inclusive YYYY-MM-DD strings; None leaves that side open.
    Summing integer paisa keeps totals and ties exact despite REAL amounts.
    """
    conn = get_db()
    try:
        return conn.execute(
            "SELECT category AS name, COUNT(*) AS entries,"
            " SUM(CAST(ROUND(amount * 100) AS INTEGER)) AS paisa"
            " FROM expenses WHERE user_id = ?"
            " AND (? IS NULL OR date >= ?)"
            " AND (? IS NULL OR date <= ?)"
            " GROUP BY category"
            " ORDER BY paisa DESC, category ASC",
            (user_id, start_date, start_date, end_date, end_date),
        ).fetchall()
    finally:
        conn.close()


# ===== BEGIN SECTION 1: transaction history =====
def get_recent_transactions(user_id, limit=10, start_date=None, end_date=None):
    """Return the user's latest expenses as dicts, newest first.

    Dates are inclusive YYYY-MM-DD strings; None leaves that side open.
    """
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT id, date, description, category, amount FROM expenses"
            " WHERE user_id = ?"
            " AND (? IS NULL OR date >= ?)"
            " AND (? IS NULL OR date <= ?)"
            " ORDER BY date DESC, id DESC LIMIT ?",
            (user_id, start_date, start_date, end_date, end_date, limit),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()
# ===== END SECTION 1: transaction history =====


# ===== BEGIN SECTION 2: summary stats =====
def get_summary_stats(user_id, start_date=None, end_date=None):
    """Return total_spent, transaction_count and top_category for one user.

    No matching expenses gives zero totals and a dash as the top category.
    """
    rows = _category_totals(user_id, start_date, end_date)
    if not rows:
        return {"total_spent": 0, "transaction_count": 0, "top_category": "—"}
    return {
        # Divide once, after summing integers, so the total stays exact.
        "total_spent": sum(row["paisa"] for row in rows) / 100,
        "transaction_count": sum(row["entries"] for row in rows),
        "top_category": rows[0]["name"],
    }
# ===== END SECTION 2: summary stats =====


# ===== BEGIN SECTION 3: category breakdown =====
def get_category_breakdown(user_id, start_date=None, end_date=None):
    """Return one user's spending per category as name, amount and pct dicts.

    Largest amount first. pct values are whole numbers that sum to exactly
    100: each share is rounded half-up and the largest category absorbs the
    rounding difference. Returns [] when there is nothing to break down.
    """
    rows = _category_totals(user_id, start_date, end_date)
    total = sum(row["paisa"] for row in rows)
    if total <= 0:
        return []
    breakdown = [
        {
            "name": row["name"],
            "amount": row["paisa"] / 100,
            "pct": (row["paisa"] * 200 + total) // (2 * total),
        }
        for row in rows
    ]
    breakdown[0]["pct"] += 100 - sum(item["pct"] for item in breakdown)
    return breakdown
# ===== END SECTION 3: category breakdown =====


def authenticate_user(email, password):
    """Return the user row if the password matches, otherwise None.

    Expects an already-normalised email.
    """
    user = get_user_by_email(email)
    if user is None:
        check_password_hash(_DUMMY_PASSWORD_HASH, password)
        return None
    if not check_password_hash(user["password_hash"], password):
        return None
    return user


def create_user(name, email, password):
    """Insert a user with a hashed password and return the new id.

    The UNIQUE constraint on email is the real guard against duplicates;
    callers may pre-check with get_user_by_email() for a friendly error,
    but two concurrent sign-ups can still race past that check.
    """
    conn = get_db()
    try:
        cursor = conn.execute(
            "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
            (name, email, generate_password_hash(password)),
        )
        conn.commit()
        return cursor.lastrowid
    except sqlite3.IntegrityError as exc:
        if "users.email" in str(exc):
            raise EmailAlreadyRegisteredError(email) from exc
        raise
    finally:
        conn.close()


def create_expense(user_id, amount, category, expense_date, description=None):
    """Insert an already-validated expense and return the new id.

    Raises ExpenseLimitError once the user has added EXPENSE_HOURLY_LIMIT
    expenses within the last hour.
    """
    conn = get_db()
    try:
        # Counting inside the INSERT keeps concurrent requests under the limit.
        cursor = conn.execute(
            "INSERT INTO expenses (user_id, amount, category, date, description)"
            " SELECT ?, ?, ?, ?, ?"
            " WHERE (SELECT COUNT(*) FROM expenses WHERE user_id = ?"
            " AND created_at > datetime('now', '-1 hour')) < ?",
            (
                user_id,
                amount,
                category,
                expense_date,
                description,
                user_id,
                EXPENSE_HOURLY_LIMIT,
            ),
        )
        conn.commit()
        if cursor.rowcount == 0:
            raise ExpenseLimitError(user_id)
        return cursor.lastrowid
    finally:
        conn.close()


def get_expense(user_id, expense_id):
    """Return the user's expense as a dict, or None if missing or not theirs."""
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT id, amount, category, date, description FROM expenses"
            " WHERE id = ? AND user_id = ?",
            (expense_id, user_id),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def update_expense(
    user_id, expense_id, amount, category, expense_date, description
):
    """Update an already-validated expense; return True if a row matched.

    The owner is part of the WHERE clause, so another user's expense is never
    changed. user_id and created_at are left alone on purpose: the hourly add
    limit counts created_at.
    """
    conn = get_db()
    try:
        cursor = conn.execute(
            "UPDATE expenses SET amount = ?, category = ?, date = ?,"
            " description = ? WHERE id = ? AND user_id = ?",
            (amount, category, expense_date, description, expense_id, user_id),
        )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def delete_expense(user_id, expense_id):
    """Delete the user's expense; return True if a row was removed."""
    conn = get_db()
    try:
        cursor = conn.execute(
            "DELETE FROM expenses WHERE id = ? AND user_id = ?",
            (expense_id, user_id),
        )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def seed_db():
    """Insert a demo user and sample expenses (amounts in PKR) once."""
    conn = get_db()
    try:
        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] > 0:
            return

        cursor = conn.execute(
            "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
            (
                "Demo User",
                "demo@spendly.com",
                generate_password_hash("demo123"),
            ),
        )
        user_id = cursor.lastrowid

        today = date.today()

        def day(number):
            return today.replace(day=number).isoformat()

        expenses = [
            (user_id, 1250.00, "Food", day(2), "Groceries"),
            (user_id, 800.00, "Transport", day(4), "Fuel"),
            (user_id, 6500.00, "Bills", day(6), "Electricity bill"),
            (user_id, 1500.00, "Health", day(9), "Pharmacy"),
            (user_id, 2000.00, "Entertainment", day(12), "Cinema tickets"),
            (user_id, 4500.00, "Shopping", day(15), "Clothes"),
            (user_id, 700.00, "Other", day(18), "Miscellaneous"),
            (user_id, 950.00, "Food", day(22), "Dinner out"),
        ]
        conn.executemany(
            "INSERT INTO expenses (user_id, amount, category, date, description)"
            " VALUES (?, ?, ?, ?, ?)",
            expenses,
        )
        conn.commit()
    finally:
        conn.close()
