import { createClient } from "@supabase/supabase-js";

import type { AppConfig } from "../config";
import type { AuthClient, PasswordCheckClient } from "./types";

/**
 * Creates the Supabase Auth client with the SDK's own session handling: it stores the session in
 * the browser (localStorage), refreshes the access token before it expires, and tells us about
 * changes through `onAuthStateChange`. There is no custom storage or refresh code.
 *
 * `detectSessionInUrl` is off because this application has no magic-link or OAuth sign-in, so it
 * has no reason to read credentials from the address bar.
 */
export function createAuthClient(config: AppConfig): AuthClient {
  const client = createClient(config.supabaseUrl, config.supabasePublishableKey, {
    auth: { detectSessionInUrl: false },
  });
  return client.auth;
}

/**
 * Creates a client for one password check. It keeps its session only in memory, does not refresh
 * it, and does not tell other tabs about it, so the user's normal session is not replaced. The
 * storage key is new every time because the SDK warns about clients that share one.
 */
export function createPasswordCheckClient(config: AppConfig): PasswordCheckClient {
  const client = createClient(config.supabaseUrl, config.supabasePublishableKey, {
    auth: {
      persistSession: false,
      autoRefreshToken: false,
      detectSessionInUrl: false,
      storageKey: `password-check-${crypto.randomUUID()}`,
    },
  });
  return client.auth;
}
