# Authentication (backend)

How the backend decides who is calling. The decision and its rationale are in [ADR-004](decisions/ADR-004-token-verification.md). Authentication here means "which verified user is this?". Whether that user may read or change a record is a separate decision that each endpoint makes (ADR-002).

Code: `backend/app/core/auth.py` (verification), `backend/app/api/deps.py` (the dependency), `backend/app/api/me.py` (the session endpoint).

## How a request is authenticated

1. The frontend sends `Authorization: Bearer <access token>` over HTTPS. Nothing else (query string, body, cookies, other headers such as `X-User-Id`) is ever used to identify the caller.
2. The backend reads exactly one `Authorization` header with the `Bearer` scheme and a token of at most 4096 characters.
3. It reads the token header only to pick a key: the algorithm must be `ES256` or `RS256`, and the `kid` must be one of the project's public keys, fetched from the URL derived from `SUPABASE_URL`.
4. It verifies the signature, issuer, audience, expiry, not-before and required claims, then requires `role` = `authenticated` and `is_anonymous` = `false`, and a canonical UUID `sub`.
5. The route receives `AuthenticatedUser(user_id)` and nothing else.

## Using it in a route

```python
from app.api.deps import CurrentUser

@router.get("/people")
def list_people(user: CurrentUser) -> ...:
    ...  # user.user_id is the verified owner; scope every query to it
```

`GET /api/v1/me` returns `{"user_id": "<uuid>"}` for a valid token. It is the permanent way for the frontend to check a session.

## Responses

| Situation | Status | Body `code` | Notes |
|---|---|---|---|
| No `Authorization` header, wrong scheme, malformed, expired, bad signature, wrong issuer or audience, missing or invalid subject, wrong role, anonymous user | 401 | `unauthorized` | Identical body for every case, plus `WWW-Authenticate: Bearer`. The response never says which check failed. |
| Signing keys cannot be obtained, or `SUPABASE_URL` is not configured | 503 | `service_unavailable` | Never a pass. No `WWW-Authenticate`. |

Both use the standard error body with a `request_id` that matches the `X-Request-ID` header ([logging-and-errors.md](logging-and-errors.md)).

## Logging

A rejection logs one WARNING with a fixed event name such as `auth_rejected_expired` or `auth_rejected_bad_audience`, and nothing else about the request. A key problem logs `auth_keys_unavailable_<category>` (see [Fetching the signing keys](#fetching-the-signing-keys)) with the exception type and frames only (no URL or error text). A missing configuration logs `auth_not_configured`. Tokens, the `Authorization` header and claims are never passed to a logger. The access log already records the status (401 or 503) and the route template.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `SUPABASE_URL` | none | The project origin, for example `https://<project-ref>.supabase.co`, with no path. Not a secret. Required in production (the application will not start without it). In development and test a missing value leaves protected endpoints answering 503. `http://` is accepted only for localhost outside production. |
| `SUPABASE_JWT_AUDIENCE` | `authenticated` | The `aud` value the backend requires. Leave the default unless your project differs. |
| `SUPABASE_JWKS_TIMEOUT_SECONDS` | `10` | Total time allowed for one fetch of the signing keys, from 1 to 30 seconds. A missing or empty value means 10. Zero, negative, non-numeric, `nan`, `inf` and out-of-range values stop the application from starting, without echoing the value. The limit cannot be switched off. |

### Fetching the signing keys

One fetch has a single **total** deadline (`SUPABASE_JWKS_TIMEOUT_SECONDS`, 10 seconds by default). It covers name resolution (DNS), connect, TLS, the response headers and the body together, so a slow resolver, a slow server or a response that arrives a byte at a time is cut off at the deadline. A response that is slow but complete inside the deadline is accepted. In addition, each connect attempt and each read may take at most 3 seconds, and never longer than the time left. The response must be HTTP 200 and at most 64 KiB, and redirects are refused. Certificates are verified against the project's host name. It connects directly to `SUPABASE_URL`: proxy environment variables such as `HTTPS_PROXY` are not used.

**Time budget and the lock.** The key provider holds its lock while it refreshes, so other requests that need keys wait behind a refresh for up to the deadline. This is the cost of a larger deadline: with the default it is at most 10 seconds, with 30 it is at most 30. Raise the setting only if your network needs it (the diagnostic below tells you when the deadline was the problem). After a failed fetch there is no new attempt for 5 seconds, and keys that have expired are never served.

**The resolver cannot be cancelled.** The operating system's name lookup (`getaddrinfo`) has no timeout and cannot be interrupted. The lookup therefore runs in a helper thread and the caller waits for it only until the deadline, then gives up and releases the lock. The abandoned lookup keeps running until the resolver returns, and its answer is discarded. At most one lookup is in flight per provider: while one is outstanding, later fetches wait for that same lookup (within their own deadlines) instead of starting another, so repeated timeouts cannot pile up threads. A caller whose lookup times out returns within the deadline plus a scheduling tolerance (the tests allow 1 second for thread start-up and a loaded runner).

**Failure categories.** A failed fetch is reported only as one of these fixed words, chosen by our code and never taken from an error message or from anything the network sent:

| Category | Meaning |
|---|---|
| `dns` | The resolver returned an error or no addresses. |
| `connect` | No address could be connected to within the per-attempt limit. |
| `tls` | The TLS handshake, certificate or host-name check failed, or the handshake stalled for the 3 second read limit while time remained. |
| `status` | The response was not HTTP 200 (including redirects). |
| `deadline` | The total deadline expired, in any phase. |
| `size` | The response was larger than 64 KiB. |
| `body` | The response was incomplete, stalled for the 3 second read limit while time remained, inconsistent with its declared length, or not a usable key set. Also the category for an unexpected internal error. |

**Total deadline versus the 3 second limits.** `deadline` means the total deadline was the limit that ran out. If a connect or a read times out when less than 3 seconds of the total deadline were left, the deadline was the binding limit and the category is `deadline`. If a single connect or read stalls for its own 3 seconds while more time remains, the peer is stalling and the category is the phase it stalled in: `connect`, `tls` (during the handshake) or `body` (while waiting for the headers or the body). Raising `SUPABASE_JWKS_TIMEOUT_SECONDS` does not help with those: it only lengthens the total, and a server that sends nothing for 3 seconds still fails after 3 seconds. A response that is slow but never silent for 3 seconds, and finishes inside the deadline, is accepted. Once the total deadline has passed, `deadline` takes precedence over every other category.

**Nothing unexpected escapes.** An unexpected internal error while fetching (for example the operating system refusing to create a thread or a socket) is also reported as one of these categories, never as its own error text: `dns` if the resolver thread cannot be started, otherwise the phase it happened in (`connect`, `tls`, or `body` when no phase fits). It starts the same 5 second failure backoff and gives the same generic 503 as any other key failure. If an address cannot be used at all (for example an IPv6 address on a host without IPv6), the next address is tried.

The log event is `auth_keys_unavailable_<category>` (for example `auth_keys_unavailable_deadline`). The API answer is always the generic `503 service_unavailable`; the category is not in the response. `python -m app.tools.check_token` prints one fixed sentence per category.

The backend needs **no** Supabase key. Never put the service-role key, the legacy JWT secret or any other privileged value in backend configuration for this purpose, and never expose them to the frontend. The frontend's own settings arrive with #11.

## The frontend side

The browser signs in with Supabase Auth, keeps the session in the SDK's default browser storage
and sends the access token as `Authorization: Bearer <token>`. How that works, how `401` and `503`
are handled, and the storage trade-off are in [frontend-auth.md](frontend-auth.md). Frontend route
guards are a convenience only; this backend remains the authorization boundary.

## Checking your real Supabase project

Automated tests use synthetic keys and tokens only. To confirm that your real project matches what the backend expects (signing algorithm, issuer, audience, role, anonymous flag and subject format) run a local check **on your own machine**. It never prints the token or personal claims, and the token never leaves your machine.

1. In the Supabase dashboard, open **Authentication → JWT signing keys** and make sure the project uses asymmetric signing keys (ES256 is recommended). A project still on the legacy secret publishes no keys and the backend will answer 503.
2. Put your **non-production** project URL in your local, git-ignored `.env`: `SUPABASE_URL=https://<project-ref>.supabase.co`.
3. Sign in to your own test user through your own means (for example the Supabase dashboard, or the sign-in screen, see [frontend-auth.md](frontend-auth.md)) and copy an access token. Do not paste it into a chat, an issue, a commit or a shell command line.
4. From `backend/`, with the virtual environment active, run:

   ```sh
   python -m app.tools.check_token
   ```

   The tool prints the keys the project publishes, asks for the token with the input hidden, and prints a short report: the algorithm, whether the `kid` is among the published keys, whether `iss` and `aud` match, the role, the anonymous flag, whether `sub` is a canonical UUID, the token lifetime, and finally "would ACCEPT" or "would REJECT: <reason>". Values that are not short plain text are not shown, and `sub`, the email and other personal claims are never printed.
5. Compare the report with the expectations printed beside each line. Anything marked `NO`, or a REJECT, means the backend and your project disagree. Tell the maintainer the **line** that disagrees (for example "role: authenticated, is_anonymous: <absent>"), not the token.
6. Revoke the session (sign out) afterwards if you pasted the token anywhere you did not intend.

The tool contacts only your project's public key endpoint.

## Checking how tokens show a recent sign-in

Exporting the whole archive needs proof that the user has just signed in again, and deleting an account
will need it too. The backend can check that proof ([reauthentication-api.md](reauthentication-api.md)). This
tool shows whether your project's tokens can give it (issue #107). It takes about five minutes.

> An access token gives access to that user's archive until it expires. Use a **non-production** project
> and a **test user**. Paste tokens only into the tool, never into a chat, an issue or a command line.

Set `SUPABASE_URL` as in the section above, start the frontend, and keep a desktop Chrome, Edge or
Firefox window open with its developer tools on the **Console** tab. This line copies the current access
token to the clipboard (the browser may first ask you to type `allow pasting`):

```js
copy(JSON.parse(localStorage[Object.keys(localStorage).find((k) => /^sb-.*-auth-token$/.test(k))]).access_token)
```

From `backend/`, with the virtual environment active, run `python -m app.tools.check_sign_in`. It asks
for three tokens, with the input hidden:

1. **After signing in.** Sign out of the app if you are signed in, then sign in. Copy the token at once.
2. **After a refresh.** Wait at least a minute. In the **same** window, run the line below. It marks the
   stored session as expired and reloads the page, so the Supabase SDK refreshes it. Once the page has
   loaded, copy the token.

   ```js
   k = Object.keys(localStorage).find((k) => /^sb-.*-auth-token$/.test(k)); s = JSON.parse(localStorage[k]); s.expires_at = 1; localStorage[k] = JSON.stringify(s); location.reload()
   ```

3. **After signing in again.** Open a private window, sign in as the **same** user, and copy the token
   there. Do not sign out of the first window before this.

If a token is not the right one, the tool says why and asks again, up to three times.

| Last line | Meaning |
|---|---|
| `SUPPORTED` | The proposed check can work with this project |
| `NOT SUPPORTED` | It would not be safe. A line marked `NO` says why |
| `NOT FINISHED` | Nothing was concluded. Run it again |

The report holds only yes or no answers and the token lifetime, so it is safe to share. Afterwards, sign
out in both windows and copy something else, so that the token is no longer on the clipboard.

The non-production project answered `SUPPORTED` on 2026-12-31. The result describes your project on that
day. Supabase can change its service, so repeat the check before release.
