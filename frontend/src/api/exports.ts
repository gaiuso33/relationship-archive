import { ApiError, type ApiClient } from "./client";
import { isUuid } from "./people";

const TICKET = /^[A-Za-z0-9_-]{43}$/;

function parseTicket(body: unknown): string {
  const ticket = typeof body === "object" && body !== null ? (body as { ticket?: unknown }).ticket : undefined;
  if (typeof ticket !== "string" || !TICKET.test(ticket)) throw new ApiError("unexpected");
  return ticket;
}

/** What to export, as the API expects it when asking. */
type ExportRequest = { scope: "person"; person_id: string } | { scope: "archive" };

/**
 * The exact file the server built. It asks for a new single-use ticket every time and uses it at
 * once. The ticket goes only in a request body, never in a URL, and is not kept.
 */
async function exportFile(api: ApiClient, request: ExportRequest, signal?: AbortSignal): Promise<Blob> {
  const ticket = parseTicket(await api.request({ method: "POST", path: "/api/v1/exports", body: request, signal }));
  try {
    const body = { scope: request.scope, ticket };
    return await api.requestFile({ method: "POST", path: "/api/v1/exports/download", body, signal });
  } catch (error) {
    // Here "not found" is about the ticket, and a new attempt gets a new ticket.
    if (error instanceof ApiError && error.kind === "not_found") {
      throw new ApiError("server", { status: 404, code: error.code, requestId: error.requestId });
    }
    throw error;
  }
}

/** The export of one person. */
export async function exportPerson(api: ApiClient, personId: string, signal?: AbortSignal): Promise<Blob> {
  if (!isUuid(personId)) throw new ApiError("not_found");
  return exportFile(api, { scope: "person", person_id: personId }, signal);
}

/** Gives the API the token of a new password sign-in, which allows one export of the whole archive. */
export async function allowArchiveExport(api: ApiClient, newToken: string, signal?: AbortSignal): Promise<void> {
  const body = { access_token: newToken, purpose: "archive_export" };
  await api.request({ method: "POST", path: "/api/v1/reauthentication", body, signal });
}

/** The export of everything the user has saved. `allowArchiveExport` must come first. */
export async function exportArchive(api: ApiClient, signal?: AbortSignal): Promise<Blob> {
  return exportFile(api, { scope: "archive" }, signal);
}

/** The name of the saved file: the UTC date and never the person's name. The server uses the same. */
export function exportFileName(now: Date): string {
  return `relationship-archive-export-${now.toISOString().slice(0, 10)}.json`;
}

/** The name of the file of the whole archive, also as the server names it. */
export function archiveFileName(now: Date): string {
  return `relationship-archive-full-export-${now.toISOString().slice(0, 10)}.json`;
}
