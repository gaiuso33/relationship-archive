import { vi } from "vitest";

import type { AuthClient, PasswordCheckClient, SessionLike } from "../auth/types";

export const USER_A = "11111111-1111-4111-8111-111111111111";
export const USER_B = "22222222-2222-4222-8222-222222222222";

export const EMAIL = "user@example.test";
export const PASSWORD = "synthetic-password";
export const NEW_TOKEN = "synthetic-new-sign-in-token";

export function sessionFor(userId: string, token = "synthetic-access-token"): SessionLike {
  return { access_token: token, user: { id: userId, email: EMAIL } };
}

export interface Deferred<T> {
  promise: Promise<T>;
  resolve(value: T): void;
  reject(reason: unknown): void;
}

export function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

type Listener = (event: string, session: SessionLike | null) => void;

/** A controllable stand-in for the Supabase Auth client. No network, no storage, no real project. */
export class FakeAuth implements AuthClient {
  session: SessionLike | null;
  listeners = new Set<Listener>();
  unsubscribed = 0;
  getSessionGate: Deferred<void> | null = null;
  signInResult: { session: SessionLike | null; error: unknown } = { session: null, error: { status: 400 } };
  signInGate: Deferred<void> | null = null;
  /**
   * How `signOut` behaves. `"network"` mirrors the real SDK (checked against 2.119.0): with the
   * network down, a local sign-out still removes the stored session and emits `SIGNED_OUT`, yet
   * returns an error because the refresh token could not be revoked. `"stuck"` returns an error
   * and leaves the session in place.
   */
  signOutMode: "ok" | "network" | "stuck" = "ok";

  getSession = vi.fn(async () => {
    const snapshot = this.session;
    if (this.getSessionGate) await this.getSessionGate.promise;
    return { data: { session: snapshot } };
  });

  onAuthStateChange = vi.fn((callback: Listener) => {
    this.listeners.add(callback);
    return {
      data: {
        subscription: {
          unsubscribe: () => {
            this.listeners.delete(callback);
            this.unsubscribed += 1;
          },
        },
      },
    };
  });

  signInWithPassword = vi.fn<AuthClient["signInWithPassword"]>(async () => {
    if (this.signInGate) await this.signInGate.promise;
    const { session, error } = this.signInResult;
    if (!error) {
      this.session = session;
      this.emit("SIGNED_IN", session);
    }
    return { data: { session: error ? null : session }, error };
  });

  signOut = vi.fn<AuthClient["signOut"]>(async () => {
    if (this.signOutMode === "stuck") return { error: { name: "AuthUnknownError" } };
    this.session = null;
    this.emit("SIGNED_OUT", null);
    return { error: this.signOutMode === "network" ? { name: "AuthRetryableFetchError", status: 0 } : null };
  });

  constructor(session: SessionLike | null = null) {
    this.session = session;
  }

  emit(event: string, session: SessionLike | null) {
    for (const listener of [...this.listeners]) listener(event, session);
  }
}

/** The separate client for one password check. It accepts only `EMAIL` with `PASSWORD`. */
export class FakePasswordCheck implements PasswordCheckClient {
  /** Answers with this error instead, if set. */
  error: unknown = null;
  gate: Deferred<void> | null = null;

  signInWithPassword = vi.fn<AuthClient["signInWithPassword"]>(async ({ email, password }) => {
    if (this.gate) await this.gate.promise;
    const error = this.error ?? (email === EMAIL && password === PASSWORD ? null : { status: 400 });
    return { data: { session: error ? null : sessionFor(USER_A, NEW_TOKEN) }, error };
  });

  signOut = vi.fn<AuthClient["signOut"]>(async () => ({ error: null }));
  dispose = vi.fn(async () => {});
}
