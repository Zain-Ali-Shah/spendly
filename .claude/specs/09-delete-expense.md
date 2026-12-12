# Spec: Delete Expense

## Overview

Step 9 lets a signed-in user remove an expense they recorded by mistake. After
Steps 7 and 8 an expense can be added and corrected, but a duplicate or wrong
entry stays in the totals forever. This step replaces the
`/expenses/<id>/delete` stub with a confirmation page that shows the expense and
asks the user to confirm. Confirming removes the row permanently, and the
profile page's stats, recent transactions and category breakdown reflect it
straight away. Each row in "Recent transactions" gets a "Delete" link next to
"Edit". This completes create, read, update and delete for expenses.

## Depends on

- **Step 1 — Database setup**: the `expenses` table and `get_db()`.
- **Step 3 — Login and Logout**: `g.user` and the `login_required` guard.
- **Step 5 — Backend connection**: the profile page reads live expense data.
- **Step 7 — Add expense**: CSRF protection on every `POST`.
- **Step 8 — Edit expense**: `get_expense()` for the owner-only lookup, and the
  "Actions" column in the transactions table.

## Routes

The existing `/expenses/<int:id>/delete` stub becomes a real route accepting
`GET` and `POST`:

- `GET /expenses/<id>/delete`: render the confirmation page. Never changes data.
  Access: logged-in, owner only.
- `POST /expenses/<id>/delete`: delete the expense. Access: logged-in, owner
  only.

| Case                                 | Result                                                            |
| ------------------------------------ | ----------------------------------------------------------------- |
| Signed out, `GET`/`POST`             | Redirect to `/login` with the sign-in message; nothing changes    |
| Expense does not exist               | `404`                                                             |
| Expense belongs to another user      | `404` (same as missing, so ids cannot be probed); nothing changes |
| `GET` by the owner                   | Confirmation page, `200`; nothing changes                         |
| `POST` by the owner                  | Row deleted, flash "Expense deleted.", redirect to `/profile`     |
| `POST` repeated for a deleted id     | `404`; no other row is affected                                   |
| `POST` with missing/wrong CSRF token | `400`; nothing changes                                            |

`id` uses the `<int:id>` converter, so non-numeric ids are a `404`.

## Database changes

No database changes. No table references `expenses`, so a row can be removed on
its own. The delete is permanent (no soft delete).

New in `database/db.py`:

- `delete_expense(user_id, expense_id)`:
  `DELETE FROM expenses WHERE id = ? AND user_id = ?`, commit, close the
  connection, and return `True` if a row was deleted and `False` otherwise

The hourly add limit counts existing rows, so deleting a recent expense frees up
that slot. This is accepted: the limit exists to stop the database growing
without bound.

## Templates

- **Create:** `templates/delete_expense.html`
  - Extends `base.html`
  - Heading "Delete expense" and a warning that this cannot be undone
  - Shows the expense's date (`short_date` filter), description (`—` if empty),
    category and amount (`Rs`, two decimals)
  - A `POST` form to `url_for('delete_expense', id=expense.id)` with the hidden
    `csrf_token` and a "Delete expense" button
  - A "Cancel" link to `url_for('profile')`
- **Modify:** `templates/profile.html`
  - Add a "Delete" link next to "Edit" in each row's "Actions" cell, to
    `url_for('delete_expense', id=tx.id)`

## Files to change

- `app.py`
  - replace the `delete_expense` stub with the `GET`/`POST` view behind
    `login_required`; fetch with `get_expense`, `abort(404)` when `None`, and
    `abort(404)` if the delete matches no row
  - import the database helper in a way that does not clash with the
    `delete_expense` view function (call it as `db.delete_expense`)
  - remove the "Placeholder routes" comment block, since no stubs remain
- `database/db.py`: add `delete_expense()`
- `templates/profile.html`: see Templates
- `static/css/profile.css`: style the "Delete" link with `var(--danger)` and
  space it from "Edit"
- `tests/test_edit_expense.py`: remove `test_delete_stub_is_unchanged`, which
  asserts the stub text
- `CLAUDE.md`: mark `GET /expenses/<id>/delete` as implemented, add
  `POST /expenses/<id>/delete`, add `delete_expense` to the helper list, and add
  `delete-expense.css` to the architecture tree

## Files to create

- `templates/delete_expense.html`
- `static/css/delete-expense.css`: styles for the confirmation page only
- `tests/test_delete_expense.py`: tests for the route table and Definition of
  done, using the fixtures in `tests/conftest.py`. Cover: signed-out `GET` and
  `POST`, missing id, another user's id (`404` on both methods and the row
  survives), `GET` showing the expense without deleting it, a valid `POST`
  removing only that row and redirecting, a repeated `POST`, a missing/wrong
  CSRF token, a forged `user_id` field being ignored, the profile stats and
  breakdown updating afterwards, and each profile row linking to its own delete
  page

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
- Only `POST` deletes; `GET` must never change data
- The delete `POST` form carries a hidden `csrf_token`
- Redirect after a successful `POST`
- Rely on Jinja autoescaping and never use `|safe` on stored values
- Currency is PKR (`Rs`) everywhere and never `$`
- No JavaScript is needed for this feature

## Definition of done

- [ ] `python app.py` starts on port 5001 without errors
- [ ] Signed out, visiting `/expenses/1/delete` redirects to `/login`
- [ ] Each row in "Recent transactions" has "Edit" and "Delete" links
- [ ] Clicking "Delete" shows that expense's date, description, category and
      amount, and nothing is deleted yet
- [ ] Clicking "Cancel" returns to `/profile` with the expense still listed
- [ ] Confirming returns to `/profile` with "Expense deleted."; the row is gone,
      the total and transaction count drop accordingly, and the category
      breakdown still sums to 100%
- [ ] Deleting the last expense shows the empty states and a total of `Rs 0.00`
- [ ] Reloading the profile page after deleting does not delete anything further
- [ ] Visiting `/expenses/99999/delete`, or the id just deleted, returns `404`
- [ ] Signed in as a second user, another user's `/expenses/<id>/delete` returns
      `404` on `GET` and `POST`, and the expense still exists
- [ ] At phone width (about 375px) the confirmation page has no horizontal
      scroll
