# Audit records

A record that an export or deletion happened, kept for the user it belongs to (issue #100). The
decision is in [ADR-005](decisions/ADR-005-export-deletion-and-audit.md), decision 1.

**Status.** Deleting a person (issue #102), exporting a person (issue #104) or the whole archive
(issue #112), and re-authentication (issue #109) are recorded.

## What a record holds

Table `audit_events` (migration `0004`):

| Column | Meaning |
|---|---|
| `id` | Internal identifier |
| `owner_id` | The verified Supabase user id. No foreign key: users live in Supabase |
| `occurred_at` | The real time of the write |
| `event_type`, `outcome` | One of the pairs below |
| `person_id` | The person concerned. No foreign key, so the record of a deletion outlives the person |

| `event_type` | `outcome` | Meaning |
|---|---|---|
| `export.person` | `issued` | An export ticket was created |
| | `downloaded` | The server produced the file |
| | `refused` | A ticket was refused. Recorded without a person, because the reason is not looked up |
| `export.archive` | `issued` | A ticket for the whole archive was created |
| | `downloaded` | The server produced the file |
| | `refused` | There was no permission, a ticket was refused, or the archive was too large. The reason is not recorded |
| `person.deletion` | `started` | A deletion is about to run |
| | `completed` | The person was deleted |
| | `failed` | This attempt deleted nothing: it failed and was undone, or another request deleted the person first |
| `reauthentication` | `accepted` | A new password sign-in gave permission for one action |
| | `refused` | A new sign-in was refused. The reason is not recorded |

A `started` with nothing after it means the outcome is unknown: the server stopped, `failed` could not
be saved, or the connection was lost while the deletion was being saved.

**Never recorded:** names, notes, interests, preferences, search text, email addresses, tokens or IP
addresses. There is no free-text column to put them in. Rejected tokens, and requests for a person
who is missing or belongs to someone else, are not recorded either.

A record still links a user to an event, so it is personal data. The API does not return records,
and they are not written to the logs.

## What the database enforces

- Only the pairs above are accepted.
- `person_id` is required, except for `export.person` with `refused`. It is not allowed for
  `export.archive` and `reauthentication`.
- An existing record cannot be changed: a trigger refuses every `UPDATE`.

**Deleting records is not blocked by the database.** No application code deletes them. They must be
deleted with the user's account, and that rule arrives with account deletion (ADR-005, stage 2). As
with any table, a database role that owns it can remove the trigger.

## Writing a record

Use `record_event` in `backend/app/services/audit.py`. It is the only code that writes to the table.

```python
record_event(session, owner_id, AuditEvent.PERSON_DELETION_STARTED, person_id=person_id)
session.commit()  # saved before the deletion begins
```

- **It does not commit.** Commit `started` on its own, before the action. Write `completed`,
  `issued` and `downloaded` in the same transaction as the action, so that neither is saved without
  the other.
- **If the record cannot be written,** it raises the standard `503` and logs `audit_write_failed`
  with the error type only. The transaction is left failed, so nothing else can be saved in it. Do
  not catch the error and carry on. To record `failed` after a problem, roll back first.
- **To add an event,** agree it in ADR-005, then change `AuditEvent`, the model's check constraint and
  a new migration together. A test compares the service's list with the approved one.

## Retention and rollback

- **Retention is undecided and nothing removes records automatically.** This must be settled, with
  account deletion, before the application has real users.
- `alembic downgrade 0003` deletes every audit record. `alembic downgrade 0005` deletes those of
  re-authentication, and `alembic downgrade 0006` those of full exports.

## Tests

`backend/tests/test_audit_events.py` runs against a real PostgreSQL. It checks every pair, the refusal
of changes, saving and undoing a record with its action, and failed writes in both log formats.
`alembic check` does not compare check constraints or triggers, so these tests are what cover them.
