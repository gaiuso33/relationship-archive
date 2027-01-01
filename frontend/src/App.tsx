import { ApiProvider } from "./api/ApiProvider";
import { AuthProvider } from "./auth/AuthProvider";
import type { AuthClient, PasswordCheckClient } from "./auth/types";
import { AppRoutes } from "./routes";

/** The router (`BrowserRouter` in `main.tsx`, a memory router in tests) wraps this component. */
export default function App({
  auth,
  createPasswordCheck,
  apiBaseUrl,
  fetchImpl,
}: {
  auth: AuthClient;
  /** Makes a separate client for checking the user's password again. */
  createPasswordCheck: () => PasswordCheckClient;
  apiBaseUrl: string;
  fetchImpl?: typeof fetch;
}) {
  return (
    <AuthProvider auth={auth} createPasswordCheck={createPasswordCheck}>
      <ApiProvider baseUrl={apiBaseUrl} fetchImpl={fetchImpl}>
        <AppRoutes />
      </ApiProvider>
    </AuthProvider>
  );
}
