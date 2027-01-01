# Relationship Archive

A private-by-default application for remembering meaningful details about the people in your life. You keep people, their birthdays and your notes in one place, and stay in control of your information. AI assistance is planned for later and is not part of the application yet.

**Stage:** v0.2 (Private Archive), in development. The core archive works locally. It is not deployed anywhere and is not ready for real personal data. [Project status](docs/project-status.md) lists what is done, what is left and the known limits.

## What works today

- Sign in and out with email and password. Accounts are created in Supabase; there is no sign-up screen yet.
- Add, view, edit and delete people, with an optional birthday, interests and preferences.
- Search people by name.
- Add and read notes about a person. The API can also edit and delete notes, but the screens for that are not built ([#70](https://github.com/gaiuso33/relationship-archive/issues/70)).
- Export one person, with all of their notes, as a JSON file.
- Each user can reach only their own records; the backend checks this on every request.

Exporting the whole archive works in the API, but its screen is not built yet ([#112](https://github.com/gaiuso33/relationship-archive/issues/112)). Account deletion, birthday views and reminders are not built.

## Stack

- Frontend: React, TypeScript, Vite (`frontend/`)
- Backend: Python, FastAPI (`backend/`)
- Database: PostgreSQL 17, SQLAlchemy and Alembic (`backend/`, `compose.yaml`)
- Sign-in: Supabase Auth. The [frontend](docs/frontend-auth.md) signs the user in and the [backend](docs/authentication.md) verifies the access tokens.
- Tests and CI: pytest, Vitest, Playwright and GitHub Actions

## Getting started

The [development guide](docs/development.md) covers prerequisites, environment configuration, running the frontend and backend, running the tests, building, and troubleshooting. To use the application in a browser you need your own Supabase project; the automated tests do not need one.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) for the workflow: issues, branch names, pull requests, testing and review.

## Documentation

- [Project status](docs/project-status.md)
- [Product requirements](docs/product-requirements.md) (draft)
- [Architecture](docs/architecture.md) and [decision records](docs/decisions/)
- [Development guide](docs/development.md)
- [End-to-end test](docs/end-to-end-tests.md), including what it does not cover
- API: [people](docs/people-api.md), [notes](docs/notes-api.md), [exports](docs/exports-api.md) and [re-authentication](docs/reauthentication-api.md)
- [Security checks](docs/security-checks.md)
