import { ApiError, type ApiClient } from "./client";
import { isUuid } from "./people";

const TICKET = /^[A-Za-z0-9_-]{43}$/;

function parseTicket(body: unknown): string {
  const ticket = typeof body === "object" && body !== null ? (body as { ticket?: unknown }).ticket : undefined;
  if (typeof ticket !== "string" || !TICKET.test(ticket)) throw new ApiError("unexpected");
  return ticket;
}

/**
 * The export of one person, as the exact file the server built. It asks for a new single-use ticket
 * every time and uses it at once. The ticket goes only in a request body, never in a URL, and is not
 * kept.
 */
export async function exportPerson(api: ApiClient, personId: string, signal?: AbortSignal): Promise<Blob> {
  if (!isUuid(personId)) throw new ApiError("not_found");
  const ticket = parseTicket(
    await api.request({ method: "POST", path: "/api/v1/exports", body: { scope: "person", person_id: personId }, signal }),
  );
  try {
    return await api.requestFile({ method: "POST", path: "/api/v1/exports/download", body: { scope: "person", ticket }, signal });
  } catch (error) {
    // Here "not found" is about the ticket, not the person, and a new attempt gets a new ticket.
    if (error instanceof ApiError && error.kind === "not_found") {
      throw new ApiError("server", { status: 404, code: error.code, requestId: error.requestId });
    }
    throw error;
  }
}

/** The name of the saved file: the UTC date and never the person's name. The server uses the same. */
export function exportFileName(now: Date): string {
  return `relationship-archive-export-${now.toISOString().slice(0, 10)}.json`;
}
