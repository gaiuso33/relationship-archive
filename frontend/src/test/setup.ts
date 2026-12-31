import "@testing-library/jest-dom/vitest";

import { cleanup, configure } from "@testing-library/react";
import { afterEach } from "vitest";

// How long `findBy…` and `waitFor` wait. On a busy machine the first screen can take over the default
// of one second to appear.
configure({ asyncUtilTimeout: 5_000 });

// Vitest globals are off, so Testing Library's automatic cleanup is registered here.
afterEach(() => {
  cleanup();
});
