import {
  PullRequestOperationError,
  PullRequestUnavailableError,
  SourceControlProviderKind,
} from "@nabla-engine/contracts";
import { expect, it } from "vite-plus/test";

import { hostToConnect } from "./pullRequestHost";

const unavailable = (
  reason: ConstructorParameters<typeof PullRequestUnavailableError>[0]["reason"],
  kind?: string,
) =>
  new PullRequestUnavailableError({
    reason,
    ...(kind === undefined ? {} : { provider: SourceControlProviderKind.make(kind) }),
  });

it("names the host a read failed on because nobody is signed in to it here", () => {
  expect(hostToConnect(unavailable("cli-unauthenticated", "github"))).toBe("GitHub");
  expect(hostToConnect(unavailable("cli-missing", "github"))).toBe("GitHub");
});

it("names none for another failure, or for a host this app does not know", () => {
  expect(hostToConnect(unavailable("cli-missing", "somewhere-else"))).toBeNull();
  expect(hostToConnect(unavailable("cli-unauthenticated"))).toBeNull();
  expect(hostToConnect(unavailable("repository-without-project", "github"))).toBeNull();
  expect(
    hostToConnect(new PullRequestOperationError({ operation: "list", detail: "HTTP 502" })),
  ).toBeNull();
  expect(hostToConnect(null)).toBeNull();
});
