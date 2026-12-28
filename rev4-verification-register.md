# Revision 4 verification register

Companion extract of `v0.2-planning-package-rev4.md` (revision 4, corrected in place on 2026-11-20). The consolidated package is the authoritative document; this file is the same text, extracted.

## 11. Verification register

Five categories. **Nothing in the third to fifth categories is evidence about the real Supabase service or the real repository migrations.**

### 11.1 Verified against repository code (read at `3b7c3b5`; clean tree; nothing run against the application)

| Fact | Where |
|---|---|
| `notes` cascades from `people` through the composite foreign key `fk_notes_person_id_owner_id_people` | `backend/app/models/note.py:27-31` |
| Routers registered: `health`, `me`, `people`, `notes`; the unsafe routes are `POST /people`, `POST /people/search`, `PATCH`/`DELETE /people/{person_id}`, note `POST`/`PATCH`/`DELETE` | `backend/app/main.py:54-57`; `backend/app/api/people.py:61,70,82,90`; `backend/app/api/notes.py:73,81,93` |
| Local development uses one superuser-style role `ra_dev`; CI uses one role `ra_ci` on a `postgres:17` service for tests and migrations | `compose.yaml`; `.github/workflows/ci.yml:59-80` |
| The backend defines **no** roles, grants, triggers or functions | a search of `backend/migrations` and `backend/app` found none |
| ADR-005 on `main` is **Proposed**; `docs/account-deletion-and-export-design.md` exists on `main`; revision 4 supersedes both once a docs pull request is approved | `docs/decisions/ADR-005-export-deletion-and-audit.md:3` |
| Local `main` is `3b7c3b5`, which is `39d1f22` plus the jsdom bump #83 (`frontend/package*.json` only) | `git log`, `git diff --stat` (read-only) |
| One `Session` per request; each service mutation commits once | **read in revision 3, not re-read in revision 4:** `backend/app/db/session.py`; `services/people.py` 59, 76, 83; `services/notes.py` 82, 109, 120 |

### 11.2 Verified against provider documentation or package code

| Fact | Source | Note |
|---|---|---|
| `SyncGoTrueAdminAPI.delete_user(id, should_soft_delete=False)` validates the UUID and sends `DELETE admin/users/{id}` with body `{"should_soft_delete": ...}` | the `supabase-auth` 2.34.1 wheel, `gotrue_admin_api.py` (read) | package code; the hosted service may differ |
| `get_user_by_id(uid)` exists (`GET admin/users/{uid}`) | same | package code only |
| Every transport error is wrapped `raise handle_exception(e) from e`; non-HTTP errors become `AuthRetryableError(message, 0)`; HTTP 502, 503, 504, 520, 521, 522, 523, 524, 530 become `AuthRetryableError(status)` | `gotrue_base_api.py`, `helpers.py` (read) | the original exception is chained, so `__cause__` is available |
| `user_not_found` is a code constant in the SDK | `errors.py` lines 16 and 155 (read) | the constant exists; **what the hosted service returns is unverified** |
| JWT fields, session, API-key guidance (revision 3 findings S6-3, S6-4, S7-4) | Supabase documentation fetched on 2026-11-12 through a summarizing tool | **not re-fetched in revision 4**: the one page I tried (the error-codes reference) was blocked by a usage limit; summaries are not verbatim |

### 11.3 Demonstrated in isolated experiments (PostgreSQL 16.15, disposable, synthetic; **not** repository migrations, **not** PostgreSQL 17)

| Demonstrated | Experiment |
|---|---|
| Ticket, note, person and marker writes refused in every non-normal phase for every writer; one-way ticket consumption | A (10 operations x 4 phases x 3 writers) |
| No ticket survives concurrent issuance with T1; control loses 100 of 100 rounds | B |
| Redemption versus T1 is serialized by the lock; at most one success; none after T1 began; 250 rounds in total | B, B2 |
| Eight concurrent redeemers produce exactly one success | B (200 rounds) |
| 68 state, tombstone, `account_deletions` and audit transition cases; a stray row aborts confirmation | C |
| Crash windows, ambiguity streak and block, independent budgets, derived exhaustion, stale fences, claim races, two simultaneous initial requests | D (41 checks) |
| Randomized invariants over 450 runs and 12,235 steps; operator recovery always possible | E |
| Lock-only actor check is forgeable by code on the application role; a role-based check is not; neither stops a call to the definer functions with any owner id | F |
| Audit pair grid from the vocabulary | G (216 cells) |
| **Lock order (correction pass):** a raw `UPDATE` of an existing row against T1 **deadlocked in 12 of 12 rounds** (the aborted side was the writer or T1, by timing), every round consistent; the guarded path 0 of 12 | H (experiment schema, PostgreSQL 16.15) |
| **Carried from revision 3, not rerun:** same session, connection and transaction; holder finishing after lease expiry; crash inside TS; holder detection on negative keys | revision 3 spike |

### 11.4 Proposed design, not demonstrated

The two-table tombstone with the `deletion_settings` minimum; the SDK exception-to-class mapping (including `__cause__` classification and the 504, 522, 524 ambiguous mapping); the worker and the operator command; the alert queries A1 to A10 and the runbook; Tier 2 in production; the lock ranks and the secondary locks (ticket-issue serialization, refusal coalescing); the redemption `statement_timeout`; the response bodies of 5.3; every numeric parameter; the `account_deletion_status` view in production form; the source scan; the O3 options.

### 11.5 Unverified assumptions (each gates something)

| ID | Assumption | Needed by |
|---|---|---|
| H1 | Repeating the same hard delete eventually returns `200` or `404 user_not_found` and never affects another identity | C6b (G3) |
| H2 | Supabase never reuses a deleted user's UUID | C6b (G3) |
| H3 | A hard delete of an unknown or already deleted id has no other side effect | C6b (G3) |
| G0 | The project's real JWT expiry and its relation to `exp - iat` | P0 |
| G1 | A password sign-in creates a new `session_id`; a refresh keeps the original `amr` password timestamp; the entry is an object with a numeric timestamp | C2 |
| G2 | The header or headers the hosted admin endpoint accepts for an `sb_secret_` key | C6b |
| G3+ | Success body; sessions gone; what Supabase retains (its audit entry records email and phone) | C6b |
| U1 | `httpx` raises `ConnectError`, `ConnectTimeout` and `PoolTimeout` only when no request was sent, and the other transport errors may follow a sent request | C6b (a unit test with the real classes) |
| U2 | The database behaves as in the experiment on PostgreSQL 17 | C6a |
| U3 | A managed provider exposes `pg_locks` to the application role, supports two roles (Tier 2) and works behind a transaction-mode pooler | #33 |
| U4 | The official `postgres` image makes `POSTGRES_USER` a superuser | informational |
| U5 | Guard and handler share the connection across the thread pool under the real server | C6a |
| U6 | The real triggers on PostgreSQL 17 behave as in experiment H for raw `UPDATE`, `DELETE` and `INSERT` against T1, and the response chosen in 5.6.3 resolves any deadlock | C6a (gate) |
| U7 | The deployment's runtime database role satisfies DG1 (5.7.5) | C6a and production (gate) |

### 11.6 Gates that must pass before implementation

| Issue | Must be true first |
|---|---|
| P0 | O10, O11; **G0** |
| C1 | O10, O3, O5, O12, O30 |
| C2 | O10, P0, C1, O6; **G1 passed and accepted** |
| C3 | O10, C1, O15, O16, O29 (value before release) |
| C4 | C2, C3; O9 before release |
| C5 | C1, O12 |
| C6a | O10, P0, C1, O3, O7, O8, O13, O26, O27; the PostgreSQL 17 tests of 5.11 written first; **the lock-order test of 5.6.3 run on PostgreSQL 17 with the real triggers and its outcome approved; DG1 verified in the actual deployment (5.7.5)** |
| C6b | C6a, C2, P0, **G2 and G3 (including H1 to H3) passed**, O1, O2, O6, O14, O22, O24, O25, O28 |
| C7 | C3 to C6, O17 |

---
