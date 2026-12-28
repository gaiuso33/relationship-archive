# Revision 4 decision register

Companion extract of `v0.2-planning-package-rev4.md` (revision 4, corrected in place on 2026-11-20). The consolidated package is the authoritative document; this file is the same text, extracted.

## 1. Decision register

Statuses: **Approved** (the owner decided), **Proposed** (my recommendation), **Unverified**, **Open**. "Blocks" is the first piece of work that cannot start or merge without the answer. Nothing in this package decides an open item.

### 1.1 Decisions already made and preserved (unchanged by revision 4)

| Decision | Source | Where it is used |
|---|---|---|
| Full-archive and individual-person JSON exports; server-generated | owner, 2026-11-08 | C3, C4, 8.1 |
| Single-use tickets bound to the authenticated user and export type; **two-minute** initial lifetime; no credentials in URLs; **no email attachments** | owner, 2026-11-08 and 2026-11-10 | 8.1, 5.6 |
| Reauthentication immediately before full-archive export and full account deletion; **none additional** for individual-person export or deletion | owner | C2, C4, 5.5 |
| Five-minute recency window, enforced by the backend against the verified `amr` password timestamp; `iat` alone is never proof | owner, 2026-11-10 | 6.2 |
| Backend-observable events only; no endpoint for Supabase sign-in failures; no attempted email addresses | owner, 2026-11-08 | 5.9 |
| Audit categories and outcomes as listed; no personal content; individual events may carry the internal person id; owner-scoped; identity-linked records deleted with the account; **retention unresolved, not invented** | owner, 2026-11-08 and 2026-11-10 | 5.9, 8.3 |
| Person deletion answers `200` with a summary (`deleted`, `notes_deleted`) | owner, 2026-11-08 | C5 |
| Temporary tombstone: retain `(owner_id, purge_after)` after identity deletion; every authenticated write path refuses a pending owner; advisory-lock protocol must be shown to cover every write path; retained until every earlier token must have expired plus a skew allowance; failed identity deletion preserves state for an idempotent retry; removed after safe expiry | owner, 2026-11-10 | 5 |
| Enforce a maximum token lifetime (`exp - iat` positive and within a configured maximum); **the value is not assumed** | owner, 2026-11-10 | 4, P0 |
| Permanent identity deletion through the supported Admin API, not soft deletion; **the exact request is not approved**; prefer the Python SDK | owner, 2026-11-10 | 7 |
| New ADR for audit storage, export delivery and the server-held credential; ADR-003 not edited; ADRs stay Proposed until approved | owner, 2026-11-08 and 2026-11-10 | 10 |
| #16 split into the seven approved children; none created yet | owner, 2026-11-10 | 3 |
| #70 stays outside v0.2; #17 uses a local auth stub; Playwright early | owner | 9 |

### 1.2 New owner decisions required by revision 4

| ID | Decision | Options and trade-off | Recommended default | Status | Blocks |
|---|---|---|---|---|---|
| **O27** | The retry budget model (replaces revision 3's O23) | **Bounded** separate budgets (worker 6, user 5, both CHECK-enforced) with operator re-arm; or a rolling window, which never exhausts but lets retries continue forever | Bounded. A provider outage longer than about 8.6 hours (the backoff schedule) needs an operator re-arm | Proposed | C6a, C6b |
| **O28** | **Operator recovery is intentionally uncapped in the current proposal:** attempts are counted and alerted at 3, but no finite cap or renewal mechanism applies unless the owner chooses one | Cap them (a ceiling that itself needs someone to raise), or leave them as the final human-driven escalation | Leave uncapped; each is one explicit command, rate-limited by the lease and the gap; it stays uncapped unless the owner chooses a finite cap or a renewal mechanism | **Open** | C6b |
| **O29** | A `statement_timeout` for the redemption transaction, independent of the export size limit | Without it a slow export generation holds the shared lock and delays a waiting T1 for as long as it runs | Set it before C3 ships; the value comes from measurement | Open (value) | C3 release |
| **O30** | Operator grants have no approved audit event | (a) record only in the `grants` counter; (b) approve a new pair for grants | (a); no new audit pair without approval | Proposed | C1 vocabulary, C6b |

### 1.3 Existing decisions whose status or wording changed in revision 4

| ID | Revision 3 | Revision 4 |
|---|---|---|
| **O6** (reauthentication on retry) | Open; "only a valid token" proposed | **Recommended and selected for the specification** (5.5): no reauthentication on a retry. This interprets "reauthentication before full account deletion" as covering the start of a deletion, not its recovery. **Needs the owner's confirmation** |
| **O23** (user retry after exhaustion) | Proposed: allowed | **Retired**, replaced by O27: the user budget is the bound |
| **O26** (role-based actor) | optional hardening | **Reframed (5.7.2): Tier 1 baseline recommended, Tier 2 deferred.** Open |
| **O22** (numbers) | retry, lease, response | adds: the two budgets and their grant steps, the minimum gap `G`, the streak `K_amb`, the audit cap `A`, the `409`/`202` bodies of 5.3 |
| **O24** (operator command) | Open | the three actions are specified (5.10.3); who may run them is still Open |
| **O3**, **O21** | Open | unchanged; O3's table now lists only the one family an ordinary writer can still repeat while pending |
| E2, E5 | proposed exceptions | **removed** |

### 1.4 Decisions still required, prioritised

**Tier 1: needed before the documentation pull request and the first implementation issues**

| ID | Decision | Status | Blocks |
|---|---|---|---|
| O10 | Accept, amend or reject the ADR-004 amendment (4) and ADR-005 (10). Both stay Proposed | Open | P0, C1, all of #16 |
| O11 | The maximum token lifetime and bounds, after reading the real Supabase expiry (G0) | Open | P0 |
| O3 | Recording of refusal events: (a), (b1), (b2) or (c) | Open | C1 constraint, C6a |
| O5 | `account.deletion*/completed` never persists; the durable outcome is `account_deletions` | Proposed | C1 constraint |
| O12 | Refuse the action if `started`, `issued` or `refused` cannot be written | Proposed | C1, C5 |
| O6 | Confirm the no-reauthentication-on-retry policy (1.3) | Proposed | C2 and C6 acceptance wording |

**Tier 2: needed before the issue they gate**

| ID | Decision | Status | Blocks |
|---|---|---|---|
| O13 | Approve or reject the C6a / C6b split (3.9) | Open | C6 planning |
| O7 | Reads allowed in every deletion phase (empty archive); idempotent `200` after completion | Proposed | C6a |
| O8 | The exception list E1, E3, E4, E6 to E9 and the contract in 5.7 | Proposed | C6a |
| O26 | Tier 1 or Tier 2 actor check (5.7.2); **the DG1 database-role gate (5.7.5) applies either way and is not an owner choice** | Open | C6a design |
| O1 | Who completes a deletion no user can retry: (a) the operator only; (b) the scheduled worker W as well. Recommend (b) | Open | C6b |
| O22 | All retry, lease, gap, budget, streak and response numbers and bodies | Open | C6b |
| O27, O30 | 1.2 | Proposed | C6a, C6b |
| O28 | 1.2: operator recovery is intentionally uncapped in the current proposal; the owner may choose a finite cap or a renewal mechanism | Open | C6b |
| O24 | Who may run the operator command | Open | C6b |
| O25 | Alert channel and heartbeat store (A1 to A10) | Open | C6b release, #33, #37 |
| O2 | Cleanup mechanism, interval and tolerated lag (15 minutes and 1 hour proposed, placeholders) | Open | C6b release, #33 |
| G1 | Live `session_id` and object-form `amr` check, **including whether a refresh resets the password timestamp.** Mandatory | Unverified | C2 |
| G2 | `sb_secret_` header check on the admin delete endpoint. Mandatory | Unverified | C6b |
| G3 | Success body; user and sessions gone; **a repeated delete answers `404 user_not_found` (H1); a new sign-up gets a new UUID (H2); hard delete of an unknown id has no side effect (H3)**; error bodies; what Supabase retains (its audit entry records email and phone) | Unverified | C6b |
| O14 | Approve the exact deletion request (7) | Open | C6b |
| O15 | JSON schema questions 1 to 9 (8.2) | Open | C3 |
| O16 | Ticket cap per owner (proposed 5); file name pattern | Proposed | C3 |
| O29 | Redemption `statement_timeout` value | Open | C3 release |

**Tier 3: can wait, but must be documented honestly**

| ID | Decision | Status |
|---|---|---|
| O4 | Audit retention period. **Not proposed.** Until chosen, rows live as long as the account; a pending or exhausted owner keeps rows until resolution | Open |
| O9 | Export size limit. **Not proposed**; measure a large synthetic archive first | Open |
| O17 | Typed phrase versus dialog confirmation | Open |
| O18 | Whether users may read their own audit records (none planned in v0.2) | Open |
| O19 | Backup, log and provider retention after deletion, **including Supabase's own audit-log entry** (7.5). Affects the wording of the deletion promise (10.1) | Open |
| O20 | Aggregate non-identifying security metrics | Open |
| O21 | A time limit for an exhausted or stale pending row (revision 4 retains it indefinitely and alerts) | Open |

**Not changed and not reopened:** the two-minute single-use ticket, owner and export-type binding, no email attachments, no personal content in audit records, reauthentication before full export and account deletion only, backend-observable events only, and #70 stays separate.

---
