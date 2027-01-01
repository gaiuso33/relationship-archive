# End-to-end test

One Playwright test (issue #17) drives the core journey in a real browser: a signed-out visitor is
sent to sign in, signs in, adds a person, adds a note, reloads the page, opens the person again
from the list, exports them and checks the file, downloads the whole archive after entering the password
again, and deletes them.

> **The live Supabase service is not tested.** Sign-in goes to a small local stand-in. A passing run
> says nothing about real accounts and password checks, token refresh, sign-out at Supabase, email
> flows, rate limits, the exact contents of real tokens, or any change Supabase makes. After
> changing the Supabase SDK or project settings, also sign in once against a real, non-production
> project.

## What is real and what is not

| Part | In this test |
|---|---|
| Frontend | **Real.** The production build, with the real Supabase SDK, in headless Chromium. It is served by `vite preview`, which forwards `/api` to the backend. |
| Backend | **Real.** The unmodified `app.main:app` in uvicorn, including token verification (ADR-004). |
| Database | **Real.** PostgreSQL with the real migrations, in a new database made for the run. |
| Supabase Auth | **Stand-in** (`frontend/e2e/support/authStub.ts`). It answers the password sign-in and sign-out, and publishes the public signing key. The backend accepts its plain `http` loopback address only outside production. |

Production hosting, CORS and other browsers are not covered either.

## Trying the full export by hand

Do this once before release, and after changing the Supabase SDK or project settings. Use a
**non-production** project, a **test user** and synthetic data, with the backend and frontend running
([development.md](development.md)) and the database migrated (`alembic upgrade head`).

1. Sign in, add two people and a note for each.
2. Open "Your data", enter a **wrong** password and press "Download my archive". It says the password could not be
   confirmed, and you are still signed in.
3. Enter the right password. The file downloads, and holds both people and their notes.
4. Reload the page and open "People". You are still signed in.
5. In the Supabase dashboard, look at the user's sessions if your plan shows them: the second sign-in is gone.
6. Delete the downloaded file and the synthetic people.

If the right password is refused with "We could not confirm that you have just entered your password", look for
`reauthentication_refused_...` in the backend's log: it names the reason.

## Running it

Set up the backend, the frontend and PostgreSQL first ([development.md](development.md), sections 2
to 5). Then, from `frontend/`:

```sh
npx playwright install --only-shell chromium   # once, and after Playwright is updated
npm run test:e2e
```

On Linux, if Chromium reports missing libraries, run `npx playwright install-deps chromium` (it needs
administrator rights).

You do not need a Supabase project, and nothing in your `.env` or `.env.local` reaches the servers
under test. The one setting used is `TEST_DATABASE_URL`, to find the PostgreSQL server; its role needs
the `CREATEDB` privilege (the Compose role has it). Ports are chosen automatically, so a running
development server is not in the way. Python comes from `backend/.venv` if it exists, otherwise from
`python` on the path; set `E2E_PYTHON` to use another.

## Data and cleanup

- The user, password, signing key and database are generated for each run. The private key stays in
  the memory of the test process.
- Everything is removed when the run ends, including after a failure or Ctrl-C. A run that is killed
  outright can leave a database behind. With no run in progress, list and remove such databases from `backend/`:

  ```sh
  python -m tests.e2e_database list
  python -m tests.e2e_database drop ra_e2e_0123456789ab_test   # a name from the list
  ```

## When it fails

Look in `frontend/e2e-artifacts/`: a screenshot, a text description of the page, and the server logs.
In CI the same folder is attached to the failed run for 7 days.

Those files are checked before they are put there. If a text file holds a token or a password of the
run, **nothing** is published and the run fails, naming the file but not the value. Screenshots cannot
be searched; they are allowed because the application never shows a token and the browser masks the
password.

**Traces and videos are off**, because a Playwright trace records request headers, including the
access token. For local debugging you can use `npm run test:e2e -- --trace on`. The trace stays in
`frontend/test-results/`, which git ignores, and is never published. Do not attach one to an issue.

## In CI

The "End-to-end journey" job runs on every pull request and on `main`. It uses no repository secrets.
It is not a required check unless the owner adds it to the `main` ruleset.

There are no automatic retries: a test that fails now and then should be fixed, not hidden.

## Adding to it

Keep this to a few critical journeys, and test details in the unit and API tests. Files ending in
`.e2e.ts` in `frontend/e2e/` are run by Playwright; `.test.ts` files there are run by Vitest.
