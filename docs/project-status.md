# Project status

**Last reviewed:** 2026-12-31, against `main` at `4b275c4`
**Current milestone:** v0.2.0, Private Archive

This page is a summary. [GitHub Issues](https://github.com/gaiuso33/relationship-archive/issues) are the source of truth for open work.

## Summary

The core archive works locally: a user can sign in, keep people and notes, and find them again. One v0.2 issue is still open, data export and deletion ([#16](https://github.com/gaiuso33/relationship-archive/issues/16)). Nothing is deployed, so do not put real personal data in it.

## What is built

| Area | State | Details |
|---|---|---|
| Sign-in | Email and password sign-in, sign-out, protected pages, token verification in the backend | [frontend-auth.md](frontend-auth.md), [authentication.md](authentication.md) |
| People | Add, view, edit, delete and search by name, in the API and the screens | [people-api.md](people-api.md), [frontend-screens.md](frontend-screens.md) |
| Notes | Add and read in the API and the screens; edit and delete in the API only | [notes-api.md](notes-api.md) |
| Ownership | A user can reach only their own records; someone else's record looks like a missing one | [people-api.md](people-api.md) |
| Logging and errors | Allowlisted log fields and fixed error messages, to keep personal content out of logs | [logging-and-errors.md](logging-and-errors.md) |
| Export of one person | A JSON file from the person's page, through a single-use ticket | [exports-api.md](exports-api.md), [frontend-screens.md](frontend-screens.md) |
| Audit records | Deleting or exporting a person is recorded, without personal content | [audit-records.md](audit-records.md) |
| CI | Frontend and backend checks, an end-to-end browser test, a secret scan and a dependency audit | [CONTRIBUTING.md](../CONTRIBUTING.md), [security-checks.md](security-checks.md) |

## What is left

**In v0.2**

- [#16](https://github.com/gaiuso33/relationship-archive/issues/16), data export and deletion. Exporting or deleting one person, with their notes, already works; full export and account deletion do not exist. The work has two stages ([ADR-005](decisions/ADR-005-export-deletion-and-audit.md#stages)):
  - **Stage 1, built:** audit records ([#100](https://github.com/gaiuso33/relationship-archive/issues/100)), the summary when a person is deleted ([#102](https://github.com/gaiuso33/relationship-archive/issues/102)) and exporting one person ([#104](https://github.com/gaiuso33/relationship-archive/issues/104)).
  - **Stage 2, re-authentication:** design accepted, not built ([#109](https://github.com/gaiuso33/relationship-archive/issues/109)).
  - **Stage 2, still proposed:** full-archive export and account deletion. The [planning package, revision 4](../v0.2-planning-package-rev4.md) is a review draft, not approved.

**Open from v0.1**

- [#1](https://github.com/gaiuso33/relationship-archive/issues/1): the [product requirements](product-requirements.md) are still a draft awaiting the owner's approval.
- Follow-ups on CI security and dependencies: [#46](https://github.com/gaiuso33/relationship-archive/issues/46), [#50](https://github.com/gaiuso33/relationship-archive/issues/50), [#51](https://github.com/gaiuso33/relationship-archive/issues/51), [#52](https://github.com/gaiuso33/relationship-archive/issues/52), [#53](https://github.com/gaiuso33/relationship-archive/issues/53).

**Outside v0.2**

- [#70](https://github.com/gaiuso33/relationship-archive/issues/70): edit and delete notes in the screens.

**Later milestones:** birthdays and reminders (v0.3), AI assistance (v0.4), public profile discovery (v0.5), production beta (v0.6).

## Known limits

- **Live Supabase is not covered by automated tests.** They use local stand-ins, so check sign-in by hand against a non-production project after changing the Supabase SDK or project settings. See [end-to-end-tests.md](end-to-end-tests.md).
- **No sign-up or password reset.** Accounts are created in Supabase. The product requirements say anyone can register (J1), which is tracked in [#98](https://github.com/gaiuso33/relationship-archive/issues/98); the open questions are listed there as U4.
- **No hosting.** The provider is not chosen ([#33](https://github.com/gaiuso33/relationship-archive/issues/33)). Production CORS and security headers wait for that decision, and backups are not set up ([#36](https://github.com/gaiuso33/relationship-archive/issues/36)).
- **One browser.** The end-to-end test runs in Chromium only.

## Next step

Stage 1 of #16 is finished. The first piece of stage 2 is re-authentication ([#109](https://github.com/gaiuso33/relationship-archive/issues/109)). The [sign-in check](authentication.md#checking-how-tokens-show-a-recent-sign-in) answered `SUPPORTED` for the non-production Supabase project on 2026-12-31, and the owner accepted the design. Three additions to it need approval before it is built. The other decisions for stage 2 are listed in the [design document](account-deletion-and-export-design.md#decisions-needed-before-stage-2).
