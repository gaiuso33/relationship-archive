import { useEffect, useRef, useState } from "react";

import type { ApiError } from "../api/client";
import { exportFileName, exportPerson } from "../api/exports";
import { useApi } from "../api/useApi";
import { ErrorPanel } from "../components/ErrorPanel";
import { toApiError } from "../hooks/useResource";
import { saveFile } from "../saveFile";

type ExportState = { status: "idle" | "exporting" | "done" } | { status: "error"; error: ApiError };

/** Downloads one person as a JSON file. Leaving the page cancels an export that is still running. */
export function ExportPersonPanel({ personId }: { personId: string }) {
  const api = useApi();
  const [state, setState] = useState<ExportState>({ status: "idle" });
  const controller = useRef<AbortController | null>(null);
  const exporting = state.status === "exporting";

  useEffect(() => () => controller.current?.abort(), []);

  async function startExport() {
    if (exporting) return;
    const abort = new AbortController();
    controller.current = abort;
    setState({ status: "exporting" });
    try {
      const file = await exportPerson(api, personId, abort.signal);
      if (abort.signal.aborted) return;
      saveFile(file, exportFileName(new Date()));
      setState({ status: "done" });
    } catch (caught) {
      if (abort.signal.aborted) return;
      setState({ status: "error", error: toApiError(caught) });
    }
  }

  return (
    <section aria-labelledby="export-heading">
      <h2 id="export-heading">Export</h2>
      <p id="export-description">
        Download this person&rsquo;s details and all of their notes as a JSON file. The file holds private information
        and is not protected once it is saved, so keep it somewhere safe.
      </p>
      {state.status === "error" && <ErrorPanel error={state.error} />}
      {/* Not `disabled` while exporting: that would take keyboard focus away from the button. */}
      <button
        type="button"
        className="secondary"
        aria-describedby="export-description"
        aria-disabled={exporting}
        onClick={startExport}
      >
        Export person
      </button>
      <p role="status">
        {exporting && "Preparing the file…"}
        {state.status === "done" && "The file is ready. Look in your browser’s downloads."}
      </p>
    </section>
  );
}
