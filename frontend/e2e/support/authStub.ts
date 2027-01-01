import { generateKeyPairSync, randomBytes, randomUUID, sign } from "node:crypto";
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";

/**
 * A local stand-in for Supabase Auth, for the end-to-end test only (issue #17).
 *
 * It implements just three things: the password sign-in and the sign-out the Supabase SDK calls, and
 * the public signing keys (JWKS) the backend fetches. The key pair and the user are generated per run and the
 * private key stays in this process's memory. Token contents follow Supabase's documentation, not
 * a real token, so passing against this stub says nothing about the live service.
 */
export interface AuthStub {
  url: string;
  email: string;
  password: string;
  publishableKey: string;
  /** Every credential that exists in this run, for checking that none reaches an artifact. */
  secrets: () => string[];
  close: () => Promise<void>;
}

const TOKEN_LIFETIME_SECONDS = 3600;
const KEY_ID = "e2e-key";

const base64url = (value: unknown) => Buffer.from(JSON.stringify(value)).toString("base64url");

async function readJson(request: IncomingMessage): Promise<Record<string, unknown>> {
  let text = "";
  for await (const chunk of request) text += String(chunk);
  try {
    const body: unknown = JSON.parse(text);
    return typeof body === "object" && body !== null ? (body as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

export async function startAuthStub(frontendOrigin: string): Promise<AuthStub> {
  const { privateKey, publicKey } = generateKeyPairSync("ec", { namedCurve: "P-256" });
  const userId = randomUUID();
  const email = `e2e-${randomBytes(4).toString("hex")}@example.test`;
  const password = randomBytes(18).toString("base64url");
  const publishableKey = `sb_publishable_${randomBytes(12).toString("hex")}`;
  const issuedTokens: string[] = [];
  let origin = "";
  let jwksRequests = 0;
  let signIns = 0;
  const signedOut: string[] = [];

  function issueSession() {
    const now = Math.floor(Date.now() / 1000);
    const header = { alg: "ES256", typ: "JWT", kid: KEY_ID };
    const claims = {
      iss: `${origin}/auth/v1`,
      aud: "authenticated",
      sub: userId,
      role: "authenticated",
      is_anonymous: false,
      iat: now,
      exp: now + TOKEN_LIFETIME_SECONDS,
      email,
      phone: "",
      app_metadata: { provider: "email", providers: ["email"] },
      user_metadata: {},
      aal: "aal1",
      amr: [{ method: "password", timestamp: now }],
      session_id: randomUUID(),
    };
    const content = `${base64url(header)}.${base64url(claims)}`;
    // JWTs use the raw r||s signature form, not the DER form that is Node's default.
    const signature = sign("sha256", Buffer.from(content), { key: privateKey, dsaEncoding: "ieee-p1363" });
    const accessToken = `${content}.${signature.toString("base64url")}`;
    const refreshToken = randomBytes(18).toString("base64url");
    issuedTokens.push(accessToken, refreshToken);
    return {
      access_token: accessToken,
      token_type: "bearer",
      expires_in: TOKEN_LIFETIME_SECONDS,
      expires_at: claims.exp,
      refresh_token: refreshToken,
      user: {
        id: userId,
        aud: "authenticated",
        role: "authenticated",
        email,
        is_anonymous: false,
        app_metadata: claims.app_metadata,
        user_metadata: {},
        created_at: new Date(now * 1000).toISOString(),
      },
    };
  }

  async function handle(request: IncomingMessage, response: ServerResponse) {
    const reply = (status: number, body?: unknown) => {
      response.writeHead(status, { "Content-Type": "application/json" });
      response.end(body === undefined ? undefined : JSON.stringify(body));
    };
    // The browser calls this from the frontend's origin, as it does with the real service.
    response.setHeader("Access-Control-Allow-Origin", frontendOrigin);
    const route = `${request.method} ${request.url}`;

    if (request.method === "OPTIONS") {
      response.setHeader("Access-Control-Allow-Methods", "GET, POST");
      response.setHeader("Access-Control-Allow-Headers", request.headers["access-control-request-headers"] ?? "");
      return reply(204);
    }
    if (route === "GET /auth/v1/.well-known/jwks.json") {
      jwksRequests += 1;
      return reply(200, { keys: [{ ...publicKey.export({ format: "jwk" }), kid: KEY_ID, alg: "ES256", use: "sig" }] });
    }
    if (route === "POST /auth/v1/token?grant_type=password") {
      if (request.headers.apikey !== publishableKey) return reply(401, { message: "Invalid API key" });
      const body = await readJson(request);
      if (body.email !== email || body.password !== password) {
        return reply(400, { code: "invalid_credentials", message: "Invalid login credentials" });
      }
      signIns += 1;
      return reply(200, issueSession());
    }
    if (route === "POST /auth/v1/logout?scope=local") {
      const token = request.headers.authorization?.replace(/^Bearer /, "") ?? "";
      if (!issuedTokens.includes(token)) return reply(401, { code: "bad_jwt", message: "Invalid token" });
      // Which sign-in it was, counted from 1. Each one issues an access and a refresh token.
      signedOut.push(`sign-in ${issuedTokens.indexOf(token) / 2 + 1}`);
      return reply(204);
    }
    // For the test only: shows that the backend really did fetch the keys from here, and which
    // sign-ins were ended.
    if (route === "GET /e2e/stats") return reply(200, { jwksRequests, signIns, signedOut });
    return reply(404, { code: "not_found", message: "Not implemented by the end-to-end stub" });
  }

  const server = createServer((request, response) => {
    handle(request, response).catch(() => response.destroy());
  });
  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  origin = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;

  return {
    url: origin,
    email,
    password,
    publishableKey,
    secrets: () => [password, ...issuedTokens],
    close: () =>
      new Promise((resolve) => {
        server.close(() => resolve());
        server.closeAllConnections();
      }),
  };
}
