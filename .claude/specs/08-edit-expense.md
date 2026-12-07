# Spec: Edit Expense

## Overview

Step 8 lets a signed-in user correct an expense they have already recorded.
Step 7 made it possible to add expenses, but a typo in the amount, category or
date can only be fixed by living with it. This step replaces the
`/expenses/<id>/edit` stub with a form pre-filled with the saved values. Valid
input updates the row in place and the profile page's stats, recent
transactions and category breakdown reflect the change straight away. Each row
in "Recent transactions" gets an "Edit" link.

## Depends on

- **Step 1 — Database setup**: the `expenses` table and `get_db()`.
- **Step 3 — Login and Logout**: `g.user` and the `login_required` guard.
- **Step 5 — Backend connection**: the profile page reads live expense data.
- **Step 7 — Add expense**: `validate_expense()`, `EXPENSE_CATEGORIES`, the
  form template and `expense-form.css`, all reused here.

## Routes

The existing `/expenses/<int:id>/edit` stub becomes a real route accepting
`GET` and `POST`:

- `GET /expenses/<id>/edit`: render the form pre-filled with the saved values.
  Access: logged-in, owner only.
- `POST /expenses/<id>/edit`: validate and update the expense. Access:
  logged-in, owner only.

| Case                                  | Result                                                            |
| ------------------------------------- | ----------------------------------------------------------------- |
| Signed out, `GET`/`POST`              | Redirect to `/login` with the sign-in message; nothing changes    |
| Expense does not exist                | `404`                                                             |
| Expense belongs to another user       | `404` (same as missing, so ids cannot be probed); nothing changes |
| Valid `POST`                          | Row updated, flash "Expense updated.", redirect to `/profile`     |
| Invalid `POST`                        | Form re-rendered with the first error and submitted values, `400` |

Form fields and validation are identical to Step 7 (same order, same messages),
reusing `validate_expense()`. The hourly add limit does not apply to edits.

`id` uses the `<int:id>` converter, so non-numeric ids are a `404`.

## Database changes

No database changes. The `expenses` table already holds everything needed.

New in `database/db.py`:

- `get_expense(user_id, expense_id)`: return the expense (`id`, `amount`,
  `category`, `date`, `description`) as a dict only if it belongs to `user_id`,
  otherwise `None`. Parameterised, filtered by both id and owner
- `update_expense(user_id, expense_id, amount, category, expense_date,
  description)`: `UPDATE ... WHERE id = ? AND user_id = ?` with already-validated
  values, commit, close the connection, and return `True` if a row was changed
  and `False` otherwise
- `get_recent_transactions()` also selects `id` so the profile page can link to
  each expense. Existing keys are unchanged

## Templates

- **Create:** none. The Step 7 form is shared between add and edit
- **Modify:** `templates/add_expense.html`
  - Drive title, heading, subtitle, form `action` and button label from
    variables supplied by the view ("Add expense" / "Save expense" vs
    "Edit expense" / "Save changes"), keeping the add page unchanged in output
  - Keep the hidden `csrf_token` input
- **Modify:** `templates/profile.html`
  - Add an "Edit" link per transaction row to `url_for('edit_expense', id=tx.id)`
- **Modify:** `static/css/profile.css`: style the "Edit" link using CSS variables

## Files to change

- `app.py`
  - replace the `edit_expense` stub with the `GET`/`POST` view behind
    `login_required`; fetch with `get_expense`, `abort(404)` when `None`
  - extend `render_expense_form` to accept the add/edit variables
  - import `get_expense` and `update_expense`
- `database/db.py`: add `get_expense()` and `update_expense()`; add `id` to
  `get_recent_transactions()`
- `templates/add_expense.html`, `templates/profile.html`,
  `static/css/profile.css`: see Templates
- `CLAUDE.md`: mark `GET /expenses/<id>/edit` as implemented, add
  `POST /expenses/<id>/edit`, and add `get_expense` and `update_expense` to the
  helper list

## Files to create

- `tests/test_edit_expense.py`: tests for the route table and Definition of
  done, using the fixtures in `tests/conftest.py`. Cover: signed-out `GET` and
  `POST`, missing id, another user's id (`404` on both methods and the row is
  unchanged), pre-filled values, a valid update persisting and redirecting,
  every validation rule with boundary values, that a rejected `POST` changes
  nothing and keeps the submitted values, a forged `user_id` field being
  ignored, a missing/wrong CSRF token returning `400`, and that the profile
  stats and breakdown update after an edit

## New dependencies

No new dependencies.

## Rules for implementation

- No SQLAlchemy or ORMs
- Parameterised queries only
- Passwords hashed with werkzeug (not touched in this step)
- Use CSS variables — never hardcode hex values
- All templates extend `base.html`
- `url_for()` for every internal link and form action
- No inline `<style>` tags or `style` attributes
- DB logic lives in `database/db.py` only
- Ownership is enforced in the SQL (`AND user_id = ?`) using `g.user["id"]`.
  Never read a user id from the form or query string
- Return `404`, not `403`, for another user's expense
- Reuse `validate_expense()` and its messages; do not duplicate the rules
- Redirect after a successful `POST`
- Rely on Jinja autoescaping and never use `|safe` on submitted values
- Currency is PKR (`Rs`) everywhere and never `$`
- The edit `POST` form carries a hidden `csrf_token`
- No JavaScript is needed for this feature
- Deleting expenses (Step 9) stays a stub

## Definition of done

- [ ] `python app.py` starts on port 5001 without errors
- [ ] Signed out, visiting `/expenses/1/edit` redirects to `/login`
- [ ] Each row in "Recent transactions" has an "Edit" link that opens the form
- [ ] The form is pre-filled with that expense's amount, category, date and
      description, and the category list holds exactly the seven categories
- [ ] Changing the amount to `999.50` and saving returns to `/profile` with
      "Expense updated."; the row, the total and the category breakdown (still
      summing to 100%) all reflect the change, and the transaction count is
      unchanged
- [ ] Clearing the description saves successfully and the list shows `—`
- [ ] Amounts `0`, `-5`, `abc` and `12.345` each show an error, keep the other
      fields filled and change nothing
- [ ] Visiting `/expenses/99999/edit` returns `404`
- [ ] Signed in as a second user, another user's `/expenses/<id>/edit` returns
      `404` on `GET` and `POST`, and the expense is unchanged
- [ ] Reloading the profile page after saving does not change anything further
- [ ] `/expenses/<id>/delete` is still the Step 9 stub
- [ ] At phone width (about 375px) the form has no horizontal scroll
