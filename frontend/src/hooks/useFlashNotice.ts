import { useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router";

import { isCount } from "../api/people";

const NOTICES = {
  person_created: "Person added.",
  person_updated: "Changes saved.",
  person_deleted: "Person deleted.",
} as const;

export type NoticeKey = keyof typeof NOTICES;

export function isNoticeKey(value: unknown): value is NoticeKey {
  return typeof value === "string" && Object.hasOwn(NOTICES, value);
}

/** What was removed and what is kept after a person is deleted. An unknown number is left out. */
function personDeletedNotice(notesDeleted: unknown): string {
  const kept = "We keep a record that a deletion happened, without their name or notes.";
  if (!isCount(notesDeleted)) return `${NOTICES.person_deleted} ${kept}`;
  if (notesDeleted === 0) return `Person deleted. They had no notes. ${kept}`;
  return `Person deleted, along with ${notesDeleted} ${notesDeleted === 1 ? "note" : "notes"}. ${kept}`;
}

/**
 * A one-time message passed through navigation, such as "Person added.". Only a fixed key travels
 * in the history entry, and for a deletion the number of notes (never a name or any text from the
 * archive). The key is looked up in a fixed table.
 */
export function useFlashNotice(): string | null {
  const location = useLocation();
  const navigate = useNavigate();
  const [notice] = useState<string | null>(() => {
    const { notice: key, notesDeleted } = (location.state ?? {}) as { notice?: unknown; notesDeleted?: unknown };
    if (!isNoticeKey(key)) return null;
    return key === "person_deleted" ? personDeletedNotice(notesDeleted) : NOTICES[key];
  });
  // Remove the key from the history entry, so reloading the page does not show the message again.
  const hasKey = notice !== null;
  const { pathname, search } = location;
  useEffect(() => {
    if (hasKey) navigate({ pathname, search }, { replace: true, state: null });
  }, [hasKey, navigate, pathname, search]);
  return notice;
}
