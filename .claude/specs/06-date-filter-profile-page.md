# Spec: Date Filter for Profile Page

## Overview

Step 6 lets a signed-in user narrow the profile page to a date range. Today
`/profile` always shows all-time figures, so a user cannot answer "what did I
spend this month?". This step adds a small From / To form to the profile page.
The chosen range is sent as query parameters, validated on the server, and
applied to the summary stats, the recent transactions list and the category
breakdown. The user card is not affected. With no dates chosen the page behaves
exactly as it did after Step 5.

## Depends on

- **Step 1 — Database setup**: the `expenses` table, with `date` stored as
  `YYYY-MM-DD` text.
- **Step 3 — Login and Logout**: `session["user_id"]` and `g.user`.
- **Step 4 — Profile page design**: `profile.html`, `profile.css` and the
  `login_required` guard.
- **Step 5 — Backend connection**: `get_summary_stats()`,
  `get_recent_transactions()` and `get_category_breakdown()`.

## Routes

No new routes. The existing route gains optional query parameters:

- `GET /profile?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD`: render the profile
  page for the signed-in user, limited to the range. Access: logged-in.

Parameter behaviour:

| Input                                    | Result                                                      |
| ---------------------------------------- | ----------------------------------------------------------- |
| Neither parameter, or both empty         | All-time data, `200`                                        |
| Only `start_date`                        | Expenses on or after that date, `200`                       |
| Only `end_date`                          | Expenses on or before that date, `200`                      |
| Both, `start_date <= end_date`           | Expenses in the range, both ends inclusive, `200`           |
| A value that is not a real `YYYY-MM-DD`  | "Please enter dates as YYYY-MM-DD.", all-time data, `400`   |
| `start_date` later than `end_date`       | "Start date must be on or before end date.", all-time data, `400` |

Surrounding whitespace is stripped from both values. On any error neither bound
is applied, so the figures are never based on half of a rejected range.

## Database changes

No database changes. `expenses.date` already holds `YYYY-MM-DD` text, which
compares correctly as a string.

Changed helpers in `database/db.py`, each gaining optional `start_date=None` and
`end_date=None` arguments (validated `YYYY-MM-DD` strings or `None`):

- `get_summary_stats(user_id, start_date=None, end_date=None)`
- `get_recent_transactions(user_id, limit=10, start_date=None, end_date=None)`
- `get_category_breakdown(user_id, start_date=None, end_date=None)`
- the private `_category_totals()`, which the summary and breakdown share, so
  the date condition for those two lives in one query

Return shapes are unchanged. Existing callers that pass no dates get the same
results as before.

## Templates

- **Create:** none
- **Modify:** `templates/profile.html`
  - Add a filter card between the user card and the summary stats containing a
    `<form method="get" action="{{ url_for('profile') }}">` with two labelled
    `<input type="date">` fields named `start_date` and `end_date`, and an
    "Apply" submit button.
  - Show a "Clear" link to `url_for('profile')` when a filter is applied or an
    error is shown.
  - Keep the submitted values in the inputs. After an invalid-format error the
    offending field is left empty.
  - Show the validation error inside the filter card with `role="alert"`.
  - When a filter is applied and `summary.transaction_count` is larger than the
    number of rows listed, show "Showing the N most recent of M transactions."
    under the "Recent transactions" title. Show it for the unfiltered view too,
    since the same limit of 10 applies there.
  - When a filter is applied and nothing matches, the empty states read
    "No expenses in this date range." and "No spending to break down in this
    date range." The existing empty messages stay for the unfiltered view.

## Files to change

- `app.py`
  - add a pure function that reads the two raw values and returns the validated
    start date, end date and error message (or `None`), next to
    `validate_registration`
  - `profile()` reads `request.args`, calls that function, passes the dates on
    through `profile_summary()`, `profile_transactions()` and
    `profile_categories()`, and returns status `400` when there is an error
- `database/db.py`: add the date arguments described above
- `templates/profile.html`: see Templates
- `static/css/profile.css`: styles for the filter card, its fields, buttons,
  error and the "showing N of M" note. Fields stack in one column below 640px
- `CLAUDE.md`: route table: note that `GET /profile` accepts `start_date` and
  `end_date`

## Files to create

- `tests/test_date_filter.py`: tests for the parameter table and the Definition
  of done, using the existing fixtures in `tests/conftest.py`. Insert expenses
  with fixed dates so results don't depend on the day the tests run. Cover:
  both bounds inclusive, each bound alone, a single-day range, an empty range,
  invalid formats (`2026-13-01`, `2026-02-30`, `20260101`, `2026-1-5`, `abc`),
  a reversed range, an SQL-injection string, signed-out access, and that one
  user's filtered view never includes another user's expenses

## New dependencies

No new dependencies.

## Rules for implementation

- No SQLAlchemy or ORMs
- Parameterised queries only. Dates are bound with `?` placeholders. Keep the
  SQL text static (for example `AND (? IS NULL OR date >= ?)`) instead of
  assembling clauses with f-strings or concatenation
- Passwords hashed with werkzeug (not touched in this step)
- Use CSS variables — never hardcode hex values
- All templates extend `base.html`
- `url_for()` for every internal link and form action
- No inline `<style>` tags. The only inline style remains the category bar width
- DB logic lives in `database/db.py` only
- Accept exactly `YYYY-MM-DD`. `date.fromisoformat()` alone also accepts
  `20260101` on Python 3.11+, so check the shape as well
- Validate on the server whatever the browser's date input enforces
- The form uses `GET`, so a filtered view can be bookmarked and reloaded
- Identity comes only from `g.user`. The query string supplies dates and nothing
  else
- Rely on Jinja autoescaping and never use `|safe` on submitted values
- No JavaScript is needed for this feature
- Currency is PKR (`Rs`) everywhere and never `$`
- Category percentages for a filtered view still sum to 100
- The recent transactions list stays capped at 10 rows. Pagination, preset
  ranges ("This month") and category filtering are out of scope
- Do not implement the expense stubs (Steps 7–9)

## Definition of done

The seed data is dated within the month in which the database was first seeded.
Below, `MM` means that month.

- [ ] `python app.py` starts on port 5001 without errors
- [ ] `/profile` with no query string shows the same figures as before (for the
      demo user: `Rs 18,200.00`, `8`, `Bills`)
- [ ] The page shows From and To date fields and an Apply button
- [ ] Filtering from `MM-01` to `MM-09` shows `Rs 10,050.00`, `4` transactions,
      top category `Bills`, and four categories whose percentages sum to 100
- [ ] Filtering from `MM-04` to `MM-04` shows only the `Rs 800.00` Fuel expense
- [ ] Setting only From to `MM-15` shows `3` transactions totalling
      `Rs 6,150.00`
- [ ] Setting only To to `MM-04` shows `2` transactions totalling `Rs 2,050.00`
- [ ] After applying, the URL contains the dates, the fields keep their values,
      and reloading shows the same result
- [ ] A range with no expenses shows `Rs 0.00`, `0`, `—` and both date-range
      empty messages, with no error
- [ ] A From date later than the To date shows "Start date must be on or before
      end date.", returns `400` and shows all-time figures
- [ ] `/profile?start_date=abc` shows "Please enter dates as YYYY-MM-DD." and
      returns `400`
- [ ] "Clear" returns to the unfiltered page
- [ ] Signed out, `/profile?start_date=MM-01` redirects to `/login`
- [ ] A newly registered user sees no demo-user expenses for any range
- [ ] At phone width (about 375px) the filter fields stack and the page has no
      horizontal scroll
- [ ] `pytest` passes, including the existing tests
