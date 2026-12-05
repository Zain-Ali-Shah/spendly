# Spec: Add Expense

## Overview

Step 7 lets a signed-in user record a new expense. Until now the only expenses
in Spendly are the seeded demo rows, so every newly registered user sees an
empty profile with no way to fill it. This step replaces the `/expenses/add`
stub with a form for amount, category, date and an optional description. Valid
input is saved against the signed-in user and shows up straight away in the
profile page's summary stats, recent transactions and category breakdown.

## Depends on

- **Step 1 — Database setup**: the `expenses` table and `get_db()`.
- **Step 3 — Login and Logout**: `session["user_id"]`, `g.user` and the
  `login_required` guard.
- **Step 5 — Backend connection**: the profile page reads live expense data.
- **Step 6 — Date filter**: `_is_iso_date()` in `app.py`, reused to validate the
  expense date.

## Routes

The existing `GET /expenses/add` stub becomes a real route and gains `POST`:

- `GET /expenses/add`: render the empty form, with the date set to today.
  Access: logged-in.
- `POST /expenses/add`: validate and save the expense. Access: logged-in.

| Case                     | Result                                                            |
| ------------------------ | ----------------------------------------------------------------- |
| Signed out, `GET`/`POST` | Redirect to `/login` with the sign-in message; nothing is saved   |
| Valid `POST`             | One row inserted, flash "Expense added.", redirect to `/profile`  |
| Invalid `POST`           | Form re-rendered with the first error and submitted values, `400` |

A user who has added 100 expenses in the last hour gets the form back with
"Too many expenses added in the last hour. Please try again later.", status
`429` and `Retry-After: 3600`.

Form fields, validated on the server in this order:

| Field         | Rule                                                                                       | Error message                                             |
| ------------- | ------------------------------------------------------------------------------------------ | --------------------------------------------------------- |
| `amount`      | Required. Stripped. ASCII digits with at most 2 decimal places (`500`, `350.50`)           | "Please enter a valid amount, for example 350 or 350.50." |
| `amount`      | Greater than 0                                                                             | "Amount must be greater than zero."                       |
| `amount`      | At most 10,000,000.00                                                                      | "Amount must be at most Rs 10,000,000.00."                |
| `category`    | Exactly one of Food, Transport, Bills, Health, Entertainment, Shopping, Other              | "Please choose a category."                               |
| `date`        | Required. Stripped. A real calendar date written as `YYYY-MM-DD`; future dates are allowed | "Please enter the date as YYYY-MM-DD."                    |
| `description` | Optional. Stripped. At most 200 characters. Blank is stored as `NULL`                      | "Description must be at most 200 characters."             |

Values such as `-5`, `+5`, `1e3`, `nan`, `inf`, `1,000`, `.5`, `5.` and `12.345`
are rejected as invalid amounts.

## Database changes

No database changes. `expenses` already has `user_id`, `amount`, `category`,
`date`, `description` and `created_at`. The table has no `CHECK` constraints on
amount or category, and adding them would mean rebuilding it, so these rules are
enforced by validation in this step.

New in `database/db.py`:

- `EXPENSE_CATEGORIES`: a tuple of the seven category names above, in that
  order. It is the single source for the dropdown and the validation
- `create_expense(user_id, amount, category, expense_date, description=None)`: insert
  one row with a parameterised query, commit, close the connection and return
  the new id. It expects already-validated values. It raises
  `ExpenseLimitError` once the user has added `EXPENSE_HOURLY_LIMIT` (100)
  expenses within the last hour

## Templates

- **Create:** `templates/add_expense.html`
  - Extends `base.html`, title "Add expense · Spendly"
  - A `<form method="post" action="{{ url_for('add_expense') }}">` with labelled
    fields: amount (`type="text"`, `inputmode="decimal"`, labelled
    "Amount (Rs)"), category (`<select>` with an empty "Choose a category"
    option first), date (`type="date"`), description (`type="text"`,
    `maxlength="200"`, marked optional)
  - A "Save expense" submit button and a "Cancel" link to `url_for('profile')`
  - The error shows above the form with `role="alert"`
  - Reuses the form classes in `style.css` (`form-group`, `form-input`,
    `btn-submit`, `auth-error`)
- **Modify:** `templates/profile.html`
  - Add an "Add expense" link to `url_for('add_expense')` in the page header

## Files to change

- `app.py`
  - replace the `add_expense` stub with the `GET`/`POST` view, behind
    `login_required`
  - add a pure `validate_expense(amount, category, expense_date, description)`
    function next to the other validators, plus its limits and messages as named
    constants
  - import `create_expense` and `EXPENSE_CATEGORIES`
- `database/db.py`: add `EXPENSE_CATEGORIES` and `create_expense()`
- `templates/profile.html`: see Templates
- `static/css/profile.css`: style the "Add expense" link in the header
- `CLAUDE.md`: mark `GET /expenses/add` and `POST /expenses/add` as implemented,
  add `create_expense` to the helper list and `expense-form.css` to the
  architecture tree

## Files to create

- `templates/add_expense.html`
- `static/css/expense-form.css`: page-specific styles only
- `tests/test_add_expense.py`: tests for both route tables and the Definition of
  done, using the fixtures in `tests/conftest.py`. Cover: signed-out `GET` and
  `POST`, every validation rule with boundary values (`0`, `0.01`,
  `10000000.00`, `10000000.01`, a 200 and a 201 character description), the
  rejected amount formats, an unknown category, invalid dates (`2026-02-30`,
  `20260101`, blank), that a rejected `POST` inserts nothing, that submitted
  values are kept and HTML-escaped, that an SQL-injection description is stored
  as plain text, that a forged `user_id` field is ignored, and that another user
  never sees the new expense

## New dependencies

No new dependencies.

## Rules for implementation

- No SQLAlchemy or ORMs
- Parameterised queries only
- Passwords hashed with werkzeug (not touched in this step)
- Use CSS variables — never hardcode hex values
- All templates extend `base.html`
- `url_for()` for every internal link and form action
- No inline `<style>` tags or `style` attributes in the new template
- DB logic lives in `database/db.py` only
- The owner of the expense is `g.user["id"]`. Never read a user id from the form
  or the query string
- Validate on the server whatever the browser enforces
- Check the amount's shape before converting it. `float()` and `Decimal()` alone
  accept `nan`, `inf` and `1e3`
- Redirect after a successful `POST`, so reloading does not save a duplicate
- Rely on Jinja autoescaping and never use `|safe` on submitted values
- Currency is PKR (`Rs`) everywhere and never `$`
- Every `POST` form (add expense, login, register, logout) carries a hidden
  `csrf_token`. A missing or wrong token returns `400`. A signed-out `POST` to a
  login-only page still redirects to `/login`
- The amount, category and date controls are marked `required`; server
  validation remains the real check
- No JavaScript is needed for this feature
- Editing and deleting expenses (Steps 8 and 9) stay as stubs. Custom
  categories, receipts and recurring expenses are out of scope

## Definition of done

- [ ] `python app.py` starts on port 5001 without errors
- [ ] Signed out, visiting `/expenses/add` redirects to `/login`
- [ ] The profile page has an "Add expense" link that opens the form
- [ ] The form shows amount, category, date (pre-filled with today) and
      description, and the category list holds exactly the seven categories
- [ ] Saving `350.50`, Food, today, "Chai" returns to `/profile` with "Expense
      added." The total rises by `Rs 350.50`, the transaction count rises by 1,
      and the category breakdown still sums to 100%
- [ ] The new expense appears in "Recent transactions" when it is among the 10
      newest, and in a date filter that covers its date
- [ ] Saving without a description succeeds and the list shows `—`
- [ ] Amounts `0`, `-5`, `abc` and `12.345` each show an error, keep the other
      fields filled and save nothing
- [ ] The browser blocks submitting with no amount, category or date
- [ ] Reloading the profile page after saving does not add the expense again
- [ ] A second user does not see the expense
- [ ] At phone width (about 375px) the form has no horizontal scroll
