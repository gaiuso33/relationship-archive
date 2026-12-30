# Exports API

Exporting one person as a JSON file (issue #104). The decisions are in
[ADR-005](decisions/ADR-005-export-deletion-and-audit.md), decisions 1 and 2. The button is on
the person's page ([frontend-screens.md](frontend-screens.md)). Exporting the whole archive is stage 2
and is not built.

Both calls need the normal bearer token. No extra sign-in is required.

| Call | Body | Success |
|---|---|---|
| `POST /api/v1/exports` | `{"scope": "person", "person_id": "..."}` | `201` `{"ticket": "...", "expires_at": "..."}` |
| `POST /api/v1/exports/download` | `{"scope": "person", "ticket": "..."}` | `200`, the file |

## The ticket

- It works **once**, for **two minutes**, and only for the user and person it was made for.
- It travels only in bodies. **Never put it in a URL**, where logs and browser history could keep it.
- The server stores only its SHA-256 hash, and does not store the file.
- Deleting the person makes their tickets useless.
- A user's used and expired tickets are removed when they next ask for an export. If they never do,
  the last ones stay until the person is deleted. They cannot be used, and hold no names or notes.

If the connection is lost during a download, the ticket may be used up. Ask for a new one.

## Errors

| Status | When |
|---|---|
| `401` | No valid bearer token |
| `404` | **Asking:** the person is missing or belongs to someone else. **Downloading:** the ticket is unknown, used, expired or someone else's. The answer does not say which |
| `422` | The body is not valid. This includes a `scope` other than `person`, and text that does not have the form of a ticket |
| `503` | The database is unavailable, or the audit record could not be written. No ticket or file is given |

If building the file fails, the ticket can still be used.

## The file

Approved by the owner on 2026-12-30. Adding, removing or renaming a field needs approval and a new
`format_version`.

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

- `people` has exactly one entry. Every note is included, newest first.
- Empty fields are kept, as `null` or `[]`. Times are in UTC.
- The file has no field for identifiers, the user's email address or audit records.
- Its name is `relationship-archive-export-YYYY-MM-DD.json` (the UTC date), never the person's name.
- It is sent as an attachment with `Cache-Control: no-store`.

## Audit records

`issued` and `downloaded` are saved together with the action, and `refused` before the `404`. A
`downloaded` record means the server produced the file, not that the user received it. Asking for a
person who is missing or belongs to someone else is not recorded. See [audit-records.md](audit-records.md).

## Size

There is no size limit, and the file is built in memory. Measured on a busy laptop with PostgreSQL 17,
one run each:

| Notes | Characters in each | File | Time | Extra memory |
|---|---|---|---|---|
| 100 | 500 | 0.1 MB | 0.1 s | 1 MB |
| 1,000 | 1,000 | 1.2 MB | 0.2 s | 7 MB |
| 10,000 | 1,000 | 11.6 MB | 2.3 s | 61 MB |
| 10,000 | 10,000 (the most a note can hold) | 101.6 MB | 6.4 s | 408 MB |

Several very large exports at once could exhaust a small server, so decide on a limit before release.
There is no rate limit either.

## Storage and tests

Table `export_tickets` (migration `0005`). `alembic downgrade 0004` removes it, and any unused tickets
stop working.

`backend/tests/test_exports_api.py` runs against a real PostgreSQL, including simultaneous downloads
and deleting a person during an export.
