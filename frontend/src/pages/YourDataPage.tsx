import { useEffect, useRef, useState, type FormEvent } from "react";

import type { ApiError } from "../api/client";
import { allowArchiveExport, archiveFileName, exportArchive } from "../api/exports";
import { useApi } from "../api/useApi";
import { useAuth } from "../auth/useAuth";
import { ErrorPanel } from "../components/ErrorPanel";
import { PageHeading } from "../components/PageHeading";
import { toApiError } from "../hooks/useResource";
import { saveFile } from "../saveFile";

const MAX_PASSWORD_LENGTH = 1024;

const PASSWORD_FAILURES = {
  rejected: "We could not confirm your password. Check it and try again.",
  rate_limited: "Too many attempts. Please wait a few minutes and try again.",
  unavailable: "We could not check your password just now. Check your connection and try again in a moment.",
  // The sign-in worked, but the API did not accept it, or its permission has run out.
  not_recent: "We could not confirm that you have just entered your password. Please try again.",
} as const;

type DownloadState =
  | { status: "idle" | "checking" | "preparing" | "done" }
  | { status: "password"; message: string }
  | { status: "error"; error: ApiError };

/** What the user can do with everything they have saved. Account deletion will belong here too. */
export function YourDataPage() {
  return (
    <>
      <PageHeading text="Your data" />
      <DownloadArchiveSection />
    </>
  );
}

/**
 * Downloads the whole archive, after the user enters their password again. The password goes only to
 * the sign-in service, never to our API, and leaves the page's state before anything is sent.
 * Leaving the page cancels a download that is still being prepared.
 */
function DownloadArchiveSection() {
  const api = useApi();
  const { confirmPassword } = useAuth();
  const [password, setPassword] = useState("");
  const [state, setState] = useState<DownloadState>({ status: "idle" });
  const controller = useRef<AbortController | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const busy = state.status === "checking" || state.status === "preparing";
  const problem = state.status === "password" ? state.message : null;

  useEffect(() => () => controller.current?.abort(), []);

  function askAgain(message: string) {
    setState({ status: "password", message });
    input.current?.focus();
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    if (password === "") return askAgain("Enter your password.");
    if (password.length > MAX_PASSWORD_LENGTH) return askAgain("That password is too long.");

    const abort = new AbortController();
    const { signal } = abort;
    controller.current = abort;
    setPassword("");
    setState({ status: "checking" });
    try {
      const result = await confirmPassword(password, async (newToken) => {
        signal.throwIfAborted();
        await allowArchiveExport(api, newToken, signal);
      });
      if (signal.aborted) return;
      if (!result.ok) return askAgain(PASSWORD_FAILURES[result.reason]);
      setState({ status: "preparing" });
      const file = await exportArchive(api, signal);
      if (signal.aborted) return;
      saveFile(file, archiveFileName(new Date()));
      setState({ status: "done" });
    } catch (caught) {
      if (signal.aborted) return;
      const error = toApiError(caught);
      if (error.kind === "forbidden") return askAgain(PASSWORD_FAILURES.not_recent);
      setState({ status: "error", error });
    }
  }

  return (
    <section aria-labelledby="download-heading">
      <h2 id="download-heading">Download everything</h2>
      <p>
        Download everyone in your archive, with their details and all of their notes, as one JSON file. The file holds
        private information and is not protected once it is saved, so keep it somewhere safe.
      </p>
      {state.status === "error" && (
        <ErrorPanel error={state.error}>
          {state.error.kind === "too_large" && (
            <p>You can still export people one at a time, from each person&rsquo;s page.</p>
          )}
        </ErrorPanel>
      )}
      <form onSubmit={handleSubmit} noValidate aria-busy={busy}>
        <div className="field">
          <label htmlFor="password">Password</label>
          <p id="password-hint" className="meta">
            Enter your password again, so that nobody else can download your archive from this device.
          </p>
          {/* Read-only and not `disabled` while busy: that would take keyboard focus away. */}
          <input
            ref={input}
            id="password"
            name="password"
            type="password"
            autoComplete="current-password"
            value={password}
            readOnly={busy}
            onChange={(event) => setPassword(event.target.value)}
            aria-invalid={problem ? true : undefined}
            aria-describedby={problem ? "password-hint password-error" : "password-hint"}
          />
          {problem && (
            <p id="password-error" className="field-error" role="alert">
              {problem}
            </p>
          )}
        </div>
        <button type="submit" aria-disabled={busy}>
          Download my archive
        </button>
      </form>
      <p role="status">
        {state.status === "checking" && "Checking your password…"}
        {state.status === "preparing" && "Preparing the file. A large archive can take a minute or more…"}
        {state.status === "done" && "The file is ready. Look in your browser’s downloads."}
      </p>
    </section>
  );
}
