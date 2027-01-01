# Re-authentication API

Proof that the user has just entered their password again, needed before exporting the whole archive
and before deleting the account (issue #109). The decision is in
[ADR-005](decisions/ADR-005-export-deletion-and-audit.md), decision 4.

**Status.** Built. [Exporting the whole archive](exports-api.md) requires it, and the "Your data" page asks for
the password ([frontend-auth.md](frontend-auth.md#checking-the-password-again)).

## How it works

1. The app signs in again with Supabase, using the password. **The password is never sent here.**
2. The app sends the new access token to this endpoint.
3. If the sign-in is acceptable, the user has permission for **one** action within **five minutes**.

`POST /api/v1/reauthentication`, with the token the app already has as the normal bearer token:

```json
{"access_token": "<token of the new sign-in>", "purpose": "archive_export"}
```

| Status | When |
|---|---|
| `201` `{"expires_at": "..."}` | Accepted |
| `401` | The bearer token is not valid |
| `403` | The new sign-in was refused. The answer does not say why |
| `422` | The body is not valid. This includes a `purpose` other than `archive_export`, and a token longer than 4,096 characters |
| `503` | The signing keys or the database are unavailable, or the audit record could not be written. No permission is given |

A refusal is `403` and not `401`, because the app treats `401` as a session that has ended.

## What is accepted

The new token must pass the same checks as any other ([authentication.md](authentication.md)), and:

- belong to the same user as the bearer token;
- have a session identifier that was never accepted before;
- be from a **different session** than the bearer token. Otherwise, just after a normal sign-in, a
  stolen token would be enough without the password;
- have exactly one password entry, entered within the last **two minutes**;
- have been issued within the last two minutes.

A time in the future is accepted up to 30 seconds ahead, to allow for clock differences. A missing or
unusable claim is a refusal, never a pass.

The log gives the reason as a fixed word, such as `reauthentication_refused_not_recent`. If every
sign-in is refused as `not_recent`, check the server's clock.

## The permission

- It works once, for its user and `purpose` only. It holds no token.
- It belongs to the user, not to one session: any valid token of that user can use it while it lasts.
- A used permission is kept until it expires, so that its sign-in cannot be accepted a second time.
- A user's expired permissions are removed when they next re-authenticate. If they never do, the last
  ones stay. They cannot be used, but they link a user to a session, so **account deletion must remove
  them**.

An action uses it like this, with `backend/app/services/reauthentication.py`. `issue_archive_ticket` in
`exports.py` is an example:

```python
if not use_permission(session, owner_id, Purpose.ARCHIVE_EXPORT):
    ...  # refuse
```

**It does not commit.** Commit it together with the action, so that a failed action leaves the
permission unused. To add a purpose, change `Purpose`, the model's check constraint and a new migration
together.

## Audit records

`reauthentication` with `accepted` is saved together with the permission, and with `refused` before the
`403`. Both are for the user of the bearer token, and name no person. `401`, `422` and unavailable
signing keys are not recorded. See [audit-records.md](audit-records.md).

## Limits

- **No rate limit.** Supabase limits password attempts, but nothing limits calls to this endpoint, and
  each refused call adds an audit record.
- It relies on how Supabase writes its tokens. That was checked for the non-production project on
  2026-12-31 and must be [checked again](authentication.md#checking-how-tokens-show-a-recent-sign-in)
  before release.
- Only a password sign-in counts.

## Storage and tests

Table `reauthentications` (migration `0006`). `alembic downgrade 0005` removes it, and also **deletes the
audit records of re-authentication**, which the earlier rules do not allow. Other records are kept.

`backend/tests/test_reauthentication_api.py` runs against a real PostgreSQL with synthetic tokens,
including simultaneous requests. No test uses a real Supabase project.
