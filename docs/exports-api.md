# Exports API

Exporting one person (issue #104) or the whole archive (issue #112) as a JSON file. The decisions are in
[ADR-005](decisions/ADR-005-export-deletion-and-audit.md), decisions 1, 2 and 4.

**Status.** Exporting one person has a button on the person's page
([frontend-screens.md](frontend-screens.md)). Exporting the whole archive works in the API only: its
screen, with the password prompt, is the second part of #112.

| Call | Body | Success |
|---|---|---|
| `POST /api/v1/exports` | `{"scope": "person", "person_id": "..."}` or `{"scope": "archive"}` | `201` `{"ticket": "...", "expires_at": "..."}` |
| `POST /api/v1/exports/download` | `{"scope": "person", "ticket": "..."}` or `{"scope": "archive", "ticket": "..."}` | `200`, the file |

Both calls need the normal bearer token. **The whole archive also needs the password again:** first get
a permission for `archive_export` ([reauthentication-api.md](reauthentication-api.md)). One permission
gives one ticket. Exporting one person neither needs nor uses a permission.

## The ticket

- It works **once**, for **two minutes**, and only for the user and export it was made for. A ticket for
  one person does not work for the archive, or the other way round.
- It travels only in bodies. **Never put it in a URL**, where logs and browser history could keep it.
- The server stores only its SHA-256 hash, and does not store the file.
- Deleting a person makes the tickets for that person useless.
- A user's used and expired tickets are removed when they next ask for an export. If they never do,
  the last ones stay: those for a person until the person is deleted, and those for the archive until
  something else removes them, so **account deletion must remove them**. They cannot be used, and hold no
  names or notes.

If the connection is lost during a download, the ticket may be used up. Ask for a new one. For the
archive, that means entering the password again.

## Errors

| Status | When |
|---|---|
| `401` | No valid bearer token |
| `403` | **Asking for the archive:** there is no permission that can be used |
| `404` | **Asking:** the person is missing or belongs to someone else. **Downloading:** the ticket is unknown, used, expired, someone else's or for the other kind of export. The answer does not say which |
| `413` | The archive is over [the size limit](#size). Neither the permission nor the ticket is used |
| `422` | The body is not valid. This includes an unknown `scope`, and text that does not have the form of a ticket |
| `503` | The database is unavailable, or the audit record could not be written. No ticket or file is given |

If something fails while the ticket is being created, the permission can still be used. If building the
file fails, the ticket can still be used.

## The file

Approved by the owner on 2026-12-30 for one person, and on 2027-01-01 for the archive. Adding,
removing or renaming a field needs approval and a new `format_version`.

```json
{
  "format": "relationship-archive-export",
  "format_version": 1,
  "scope": "person",
  "exported_at": "2026-12-30T12:00:00Z",
  "people": [
    {
      "display_name": "Sample Person",
      "birthday": "1990-05-04",
      "timezone": "Africa/Lagos",
      "interests": ["synthetic interest"],
      "preferences": ["synthetic preference"],
      "created_at": "2026-12-01T09:00:00Z",
      "updated_at": "2026-12-01T09:00:00Z",
      "notes": [
        {
          "content": "Synthetic note.",
          "created_at": "2026-12-02T09:00:00Z",
          "updated_at": "2026-12-02T09:00:00Z"
        }
      ]
    }
  ]
}
```

- `scope` is `person` or `archive`. Nothing else in the format differs.
- For one person, `people` has exactly one entry. For the archive it has everyone, in the order of the
  list on the screen, and is `[]` if there is no one.
- Every note is included, newest first.
- Empty fields are kept, as `null` or `[]`. Times are in UTC.
- The file has no field for identifiers, the user's email address or audit records.
- Its name is `relationship-archive-export-YYYY-MM-DD.json` for one person, never their name, and
  `relationship-archive-full-export-YYYY-MM-DD.json` for the archive. The date is in UTC.
- The archive is shown as it was at one moment. A change made while the file is being built is not in it.
- It is sent as an attachment with `Cache-Control: no-store`.

## Audit records

`export.person` and `export.archive` are recorded. `issued` and `downloaded` are saved together with the
action, and `refused` before a `403`, `404` or `413` about a permission, a ticket or the size. A
`downloaded` record means the server produced the file, not that the user received it. Asking for a
person who is missing or belongs to someone else is not recorded. See [audit-records.md](audit-records.md).

## Size

**The archive: 50 MB** (50,000,000 bytes), approved by the owner. The file is complete in memory before it is
sent, so a few very large ones at once could otherwise stop a small server. The size is checked when
asking, by building the file without keeping it, and again when downloading. Someone over the limit
can still export people one at a time.

Measured near the limit on a very busy laptop with PostgreSQL 17, one run each:

| People | Notes | Characters in each | File | Asking | Downloading | Extra memory |
|---|---|---|---|---|---|---|
| 100 | 4,800 | 10,000 | 48.8 MB | 9.6 s | 3.6 s | 43 MB |
| 1,000 | 42,000 | 1,000 | 48.8 MB | 13.7 s | 11.9 s | 38 MB |
| 3,000 | 240,000 | 30 | 45.2 MB | 69.0 s | 71.7 s | 45 MB |
| 1,000 | 60,000 | 1,000 | refused | 14.4 s | | 2 MB |

The time depends mostly on the number of notes, and each call uses one database connection for as long as
it runs. The memory does not include what the web server needs to send the file. When hosting is chosen,
check that its time limit for a request is long enough.

**One person: no limit.** Measured on a busy laptop with PostgreSQL 17,
one run each:

| Notes | Characters in each | File | Time | Extra memory |
|---|---|---|---|---|
| 100 | 500 | 0.1 MB | 0.1 s | 1 MB |
| 1,000 | 1,000 | 1.2 MB | 0.2 s | 7 MB |
| 10,000 | 1,000 | 11.6 MB | 2.3 s | 61 MB |
| 10,000 | 10,000 (the most a note can hold) | 101.6 MB | 6.4 s | 408 MB |

Several very large exports of one person at once could exhaust a small server, so decide on a limit for
them before release. There is no rate limit either.

## Storage and tests

Table `export_tickets` (migration `0005`; tickets for the archive, `0007`). `alembic downgrade 0006` deletes the
tickets for the archive **and the audit records of full exports**, which the earlier rules do not
allow. `alembic downgrade 0004` removes the table.

`backend/tests/test_exports_api.py` and `test_archive_export_api.py` run against a real PostgreSQL, including
simultaneous requests and changes made during an export.
