# ADR-005: Export Delivery, Audit Records and Account Deletion

- **Status:** **Accepted in part.** The stage 1 parts are accepted on merge of the pull request that adds this split; of stage 2, re-authentication (decision 4) and full-archive export are accepted, and their backend is implemented: see [reauthentication-api.md](../reauthentication-api.md) and [exports-api.md](../exports-api.md); the rest is still **Proposed**. Audit records and the person deletion summary (decision 5) are implemented: see [audit-records.md](../audit-records.md) and [people-api.md](../people-api.md). Exporting one person is implemented: see [exports-api.md](../exports-api.md). See [Stages](#stages).
- **Date:** 2026-11-09
- **Decision owners:** Project maintainer
- **Relates to:** [ADR-002](ADR-002-authentication-and-authorization.md) (server-side authorization; privileged credentials stay on the server), [ADR-003](ADR-003-data-and-privacy.md) (export, deletion, no personal content in logs; **not edited**), [ADR-004](ADR-004-token-verification.md) (local token verification), the product requirements (sections 7.2 and 7.4, J10 to J12) and issue #16.

## Status history

- **Proposed, 2026-11-09.** The whole ADR.
- **Accepted in part, 2026-12-30.** The project owner agreed to deliver #16 in two stages, to accept only the stage 1 parts, and to refuse an action whose audit record cannot be written.
- **JSON fields approved, 2026-12-30.** The owner approved the contents of the exported file for one person (issue #104).
- **Re-authentication accepted, 2026-12-31.** The check of real Supabase tokens (issue #107) answered `SUPPORTED`, and the owner approved the mechanism, its time limits and then three additions to it (decision 4, issue #109).
- **Full-archive export accepted, 2027-01-01.** The owner approved the contents of its file, a 50 MB limit, its audit events and its place on a new "Your data" page (issue #112).

## Stages

| Stage | Covers | Status |
|---|---|---|
| **1** | Audit records for the stage 1 events, exporting one person, and the person deletion summary (decisions 1, 2 and 5, where marked) | **Accepted** |
| **2** | Re-authentication, full-archive export and account deletion, including the server-held credential and the pending-deletion state (decisions 3 and 4, and the marked parts of 1 and 2) | **Accepted:** decision 4, full-archive export, and the audit events of both. **Proposed:** the rest |

Stage 1 needs no Supabase credential, scheduled job or hosting decision; account deletion needs a credential, and its cleanup depends on hosting. **Issue #16 stays open until both stages are done, and stage 2 must be finished before the application has real users.** The cost of the split is a follow-up change: stage 2 must add its pending-deletion check to the stage 1 routes and remove the stage 1 tables' rows when an account is deleted.

## Context

Issue #16 adds export and deletion. The owner has decided what the product does (product requirements section 7.2, "Owner-decided"). Three things need a design decision of their own, and ADR-003 is accepted and is not changed here: where audit records live, how an export reaches the user, and how the backend may delete a Supabase identity. A fourth, how the backend knows the user has just re-authenticated, is decision 4.

## Decisions

### 1. Audit records live in the primary database, not in logs

**Accepted (stage 1):**

- A table `audit_events` in PostgreSQL, written by the backend only: `id`, `owner_id`, `occurred_at`, `event_type`, `outcome`, and an optional `person_id`. `event_type` and `outcome` are fixed vocabularies, and a check constraint allows only the listed pairs. **There is no free-text column**, so a name, note, interest, preference or search text cannot be stored by accident.
- `person_id` has no foreign key, because the record of a deletion must outlive the person it refers to.
- Application logs stay as they are (no user identifiers, no personal content: [logging-and-errors.md](../logging-and-errors.md)). Audit records are a separate, owner-scoped store, never returned to another user. Stage 1 adds no endpoint for reading them.
- **Stage 1 events:**

  | `event_type` | Outcomes | When |
  |---|---|---|
  | `export.person` | `issued`, `downloaded`, `refused` | A ticket is created, is redeemed, or is refused at redemption (unknown, expired, already used, wrong user or wrong type). Stage 1 has one type, so any other type is an invalid request (`422`) and is not recorded; refusals for the wrong type start with stage 2 |
  | `person.deletion` | `started`, `completed`, `failed` | Before the deletion, with the deletion, or after this attempt deleted nothing |

- **If the audit record cannot be written, the action does not happen:**
  - `person.deletion/started` is committed before the deletion begins. If it cannot be written, the request answers `503` and nothing is deleted.
  - `person.deletion/completed`, `export.person/issued` and `export.person/downloaded` are written in the same transaction as the action, so neither can exist without the other.
  - `export.person/refused` is committed before the refusal is answered. If it cannot be written, the answer is `503`.
  - `person.deletion/failed` is best effort: nothing was deleted, and the committed `started` record already shows the attempt. If the connection is lost while the deletion is being committed, the outcome is unknown, so `failed` is not recorded.
- **Deliberately not recorded:** rejected or invalid tokens (no verified user, and the volume is chosen by whoever sends them; these stay as counted, privacy-safe log events), requests for a person who is missing or belongs to someone else (reported as `404`; recording them is a separate decision), and attempted email addresses.
- **Retention is Unresolved.** No period is chosen here. Until the owner decides, rows are kept for the life of the account, and the documentation must say so.

**Accepted (stage 2):** `reauthentication` with the outcomes `accepted` and `refused`, and `export.archive` with `issued`, `downloaded` and `refused`. Neither names a person. `export.archive/refused` covers a missing permission, an unusable ticket and an archive that is too large, and like the others it is committed before the refusal is answered.

**Proposed (stage 2):** the events for account deletion and writes refused while a deletion is pending, and exactly when audit records are removed during an account deletion. The owner has decided that identity-linked audit records are deleted with the account and that only a non-identifying timestamp and outcome remain, in `account_deletions(deleted_at, outcome)`. Stage 2 adds its event pairs in its own migration.

### 2. Export delivery uses a single-use ticket sent in a request body

**Accepted (stage 1), for exporting one person.** The flow is in [account-deletion-and-export-design.md](../account-deletion-and-export-design.md#export-ticket-and-download-flow). In summary: the client asks for an export; the server returns an unguessable ticket in the response **body**; the client redeems it with a second `POST` whose **body** carries the ticket, with its normal bearer token; the server generates the JSON at that moment. The ticket is bound to the user, the export type and the person, expires after two minutes (the initial value), and works once. Only its hash is stored. Nothing is sent by email, and no ticket or token appears in a URL, so none can reach an access log, the browser history or a referrer. Exporting one person needs no additional re-authentication.

The JSON fields are approved and listed in [exports-api.md](../exports-api.md#the-file).

**Accepted (stage 2), for the full archive.** The same ticket flow, with recent re-authentication first (decision 4). Using the permission, creating the ticket and writing the audit record are one transaction. The file may hold at most **50 MB**, because it is complete in memory before it is sent. A larger archive is refused before the permission or the ticket is used, and the user can still export people one at a time. Sending the file in pieces was rejected: it needs no limit, but a failure part of the way through would leave a broken file after the server had reported success.

### 3. Identity deletion uses one narrow, server-held credential

**Proposed (stage 2).**

- Deleting the Supabase identity requires a privileged key (a Supabase secret or service-role key). Per ADR-002 it stays on the server: an environment variable read only by the backend, never in the frontend bundle, in `VITE_*` variables, in logs or in test fixtures.
- It is used by **one** small module that makes **one** call (delete the user, permanently, not a soft delete). The exact request must be checked against Supabase's current documentation before implementation. It has a timeout and a fixed error category, and the key is never part of an error message.
- Without the key configured, account deletion answers 503 and deletes nothing, so a missing secret can never half-delete an account. Tests use a fake client.
- **Risk to accept:** the key can administer every user in the project. Supabase does not offer a narrower key for this single call. The mitigations are server-only storage, rotation, and where it is kept in production, which depends on the hosting decision (#33). A separate service holding the key is possible but adds infrastructure and is not proposed.

### 4. A new password sign-in proves "re-authenticated immediately before"

**Accepted (stage 2).** The backend is implemented (issue #109): see [reauthentication-api.md](../reauthentication-api.md).

- The app signs in again directly with Supabase and sends the new access token to the backend. The backend never sees the password.
- The backend accepts it only if it belongs to the same user, the password was entered within the last **2 minutes**, and that sign-in has not been used for this before.
- It refuses a token from the session the request already uses, so a stolen token is not enough just after a normal sign-in.
- It then gives permission for **one** action with **one** stated purpose, which expires after **5 minutes**. A used permission is kept until then, so that its sign-in cannot be accepted again.
- Accepted and refused attempts are both audited.

`iat` alone is not proof, because a refresh issues a new token, and Supabase's `reauthenticate()` produces nothing a backend can verify. The mechanism relies on two behaviours of Supabase that were checked against a real, non-production project on 2026-12-31: a refresh keeps the session and the password time, and a new sign-in changes both. Supabase can change them, so the check must be repeated before release.

The full mechanism and the results of the check are in the design document ([Re-authentication](../account-deletion-and-export-design.md#re-authentication)).

### 5. Deleting a person answers with a summary

**Accepted (stage 1).** `DELETE /api/v1/people/{person_id}` answers `200` with `{"deleted": true, "notes_deleted": N}` instead of `204`. The count is read in the same transaction as the deletion. A person who is missing or belongs to someone else is still `404`. No additional re-authentication is required. The API documentation, the frontend client and the tests change in the same pull request.

## Alternatives considered

- **Audit in logs only.** Rejected: the logs deliberately carry no user identifiers, and they are not owner-scoped or deletable per account.
- **Free-text audit messages.** Rejected: they invite personal content.
- **A download link that carries the ticket in the URL.** Rejected by the owner's rule against credentials in query strings or anything an access log could record. A consumed or expired ticket is harmless, but a ticket in a log before it is used is not.
- **Storing the generated export until download.** Rejected: it would create a second copy of the archive at rest. The file is generated when redeemed.
- **Deleting the Supabase identity first.** Rejected: if the database step then failed, the data would be left without an owner able to sign in and delete it.

## Consequences

- New tables in stage 1: `audit_events` and `export_tickets`. In stage 2: `account_deletions`, plus temporary operational tables for re-authentication markers and `account_deletion_state` (see the design document). Each has a migration, owner-isolation tests and deletion tests.
- Stage 1: if the audit table cannot be written, exporting and deleting a person are unavailable (`503`) until it can.
- Stage 1: until stage 2 exists, audit rows have no automatic removal.
- Stage 2: a new server secret for account deletion, absent in development and test.
- Stage 1: the delete-person call changes from `204` to `200` with a small summary (owner-decided).
- Stage 2: every write route is affected by the pending-deletion check (design document), so it is enforced centrally, not per route.
- Account deletion must also remove the user's tickets for the full archive, which have no person to be deleted with.
- Audit retention and backup and provider retention stay open.

## Review this decision before

Adding sharing or delegated access, administrative access to records, any new authentication provider or method (the re-authentication check assumes email and password), moving away from local token verification, or adding a feature that sends personal data to an external service.
